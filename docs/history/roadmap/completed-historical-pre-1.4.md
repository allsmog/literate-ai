# Completed historical roadmap items (pre-1.4)

- **Status:** historical
- **Owning queue item:** [SUBTRACT-HYGIENE-001](../../roadmap/active-work.md#x-subtract-hygiene-001-compact-roadmap-and-projectmd-bloat-decompose-core-monoliths-and-simplify-custody-re-traversals)
- **Completion / archival evidence:** [1.5.0 velocity and pruning plan](../../roadmap/1.5-velocity-and-pruning.md)

Completed `[x]` roadmap items outside active `1.3.1`/`1.4.0`/`1.5.0` release manifests (and not already stored in `completed-before-sdlc-review.md`), archived verbatim under SUBTRACT-HYGIENE-001.

## Archived items

### [x] RELEASE-0.9-READINESS-001 — Remove hosted-runner timing from browser readiness

- **Priority:** P0 (a nondeterministic macOS full-suite failure prevents a trustworthy
      0.9.0 release gate)
- **Release target:** 0.9.0
- **GitHub issue:** [#237](https://github.com/NVIDIA-dev/literate-ai/issues/237)
- **Conclusion:** The production browser-frontend readiness loop retains its bounded
      contract deadline and HTTP probe. The unit fixture must control readiness state
      directly instead of asking a heavily loaded hosted runner to schedule a real
      child HTTP server before that deadline.
- **Evidence:**
  - [x] The observed macOS Python 3.14 failure occurred after 2,926 otherwise passing
        tests at the readiness deadline; the same lifecycle passed the complete local
        suite and other platform jobs, supporting scheduling-sensitive fixture setup
        rather than a deterministic lifecycle failure.
  - [x] The regression returns two not-ready observations before readiness, proves
        both browser viewports run, and asserts process-tree stop/release on success.
  - [x] A controlled monotonic deadline with readiness held false produces the exact
        bounded timeout and still asserts process-tree stop/release.

### [x] RELEASE-0.9-DEFECTS-001 — Resolve the pre-release integration defect cluster

- **Priority:** P0/P1 (release-blocking correctness and operability found while
      exercising the already-landed 0.9.0 architecture)
- **Release target:** 0.9.0
- **GitHub issues:** [#219](https://github.com/NVIDIA-dev/literate-ai/issues/219),
      [#220](https://github.com/NVIDIA-dev/literate-ai/issues/220),
      [#221](https://github.com/NVIDIA-dev/literate-ai/issues/221),
      [#222](https://github.com/NVIDIA-dev/literate-ai/issues/222),
      [#223](https://github.com/NVIDIA-dev/literate-ai/issues/223),
      [#224](https://github.com/NVIDIA-dev/literate-ai/issues/224),
      [#225](https://github.com/NVIDIA-dev/literate-ai/issues/225),
      [#226](https://github.com/NVIDIA-dev/literate-ai/issues/226),
      [#227](https://github.com/NVIDIA-dev/literate-ai/issues/227), and
      [#228](https://github.com/NVIDIA-dev/literate-ai/issues/228)
- **Conclusion:** Fix the violated boundary contracts rather than masking their
      symptoms. Atomic update rollback restores directory shape and preserves the
      validation diagnostic; conversion derives repository policy from Git or fails
      closed; package catalogs remain whitespace-clean; Git transfer policy is shared,
      progress-aware, provenance-recorded, and large-repository-safe; worker checkout
      is shallow by default with explicit bounded/full-history modes; wheelhouse export
      owns a disposable resolver rather than assuming the CLI environment contains
      pip; installed-distribution identity excludes bounded installer bookkeeping;
      editable metadata drift is explicit; Standard source failures retain bounded,
      redacted coding-CLI diagnostics outside derivation identities.
- **Evidence:**
  - [x] Rollback tests prove upstream-added directory skeletons disappear and the
        original validation code/message survives after restored bytes.
  - [x] Real-Git conversion tests derive a non-`main` remote HEAD and reject an
        ambiguous remote unless `--default-branch` is explicit.
  - [x] Catalog parity tests reject blank lines at EOF in both framework and template
        package Flavor specifications.
  - [x] Injected-clock Git tests allow active work beyond five minutes, terminate quiet
        work at the inactivity bound, and carry per-field policy provenance through
        lineage and parent checkout.
  - [x] Worker command and functional Git tests cover depth-one branch, tag, and exact
        reachable-SHA materialization plus bounded-depth and full-history opt-ins.
  - [x] Unit and wheel-smoke integration cover uv-tool wheelhouse export, pip bootstrap
        of that exact wheel, installer-invariant identity, and payload/metadata drift.
  - [x] Version-authority tests distinguish stale editable metadata from strict
        non-editable wheel mismatch.
  - [x] Standard lifecycle regression preserves
        `coding_cli.generated_metadata_invalid` while bounding and redacting its detail;
        uncoded exceptions retain the generic runner-failure code.

### [x] RELEASE-0.9-DEFECTS-002 — Resolve defects found by installed lifecycle qualification

- **Priority:** P0 (the installed distribution, focused service test, and host
      install/uninstall cycle each exposed a deterministic release-gate defect)
- **Release target:** 0.9.0
- **GitHub issues:** [#231](https://github.com/NVIDIA-dev/literate-ai/issues/231),
      [#232](https://github.com/NVIDIA-dev/literate-ai/issues/232), and
      [#233](https://github.com/NVIDIA-dev/literate-ai/issues/233),
      [#241](https://github.com/NVIDIA-dev/literate-ai/issues/241), and
      [#242](https://github.com/NVIDIA-dev/literate-ai/issues/242), and
      [#248](https://github.com/NVIDIA-dev/literate-ai/issues/248)
- **Conclusion:** Repair each violated contract independently. Keep compatibility
      allowlists synchronized with the shipped catalogs; make service test doubles
      implement the production entrypoint-aware call shape; force a same-version host
      install to replace stale console scripts; isolate the private Python closure from
      repository bytecode and interpreter startup policy; remove only
      manifest-named install assets while preserving independently owned siblings; and
      keep installer fixtures native to their host while treating environment names
      case-insensitively on Windows. Atomically claim shared Windows Job Object
      ownership before termination so concurrent bounded-output readers cannot
      double-close or dereference a cleared handle. Treat uv's recorded
      `uv_build.json` as installer bookkeeping, just like `uv_cache.json`, so pip and
      uv reconstruct one logical framework payload from the same wheel; then
      re-pin the lifecycle driver only after the implementation set is final.
- **Implementation:**
  - [x] Add both multi-entrypoint evidence schemas to the v2 compatibility allowlist
        and exercise the packaged catalog (#231, `8fb36224`).
  - [x] Update packaged-service doubles to accept and assert the optional third
        `package_entrypoint` argument so their assertions execute (#232).
  - [x] Route capability probes through the shared SSH helper so the configured
        transport and POSIX/Windows command boundary are honored.
  - [x] Force same-version pip replacement and make uninstall preserve sibling tools,
        caches, worker data, configuration, and state not named by its manifest.
  - [x] Run the private-runtime pip install with ambient `PYTHON*` startup policy
        removed, so Make's repository `PYTHONPYCACHEPREFIX` cannot place recorded
        bytecode outside the installed environment; preserve operator package-index
        and proxy policy for this online host installer.
  - [x] Canonically order multiple verifier-command results during source-only
        admission and reject duplicate command authority before execution.
  - [x] Select the verified native worker-bootstrap launcher before legacy user or
        ambient `litai` commands, using the same selection for lifecycle execution
        and evidence acknowledgement.
  - [x] Make the installer regression construct the current host's native venv and
        launcher shape, and assert preserved pip/index/proxy policy by case-insensitive
        environment-variable name (#241).
  - [x] Give `ProcessTreeOwnership` one synchronized Job Object claim operation and
        route concurrent termination/release through it (#242).
  - [x] Exclude uv's recorded `uv_build.json` installer detail from both independent
        installed-distribution observers without excluding framework-owned metadata
        (#248).
  - [x] Review the final declared TCB diff, record the lifecycle-driver identity, and
        retain clean gate evidence (#233).
- **Evidence:**
  - [x] The focused catalog, packaged-service, SSH transport/probe, installer, and
        uninstaller regressions pass.
  - [x] The failing exact install contained 401 recorded bytecode paths under the
        repository object cache; the same clean source installed outside Make had no
        payload paths outside its private runtime, falsifying wheel/source corruption
        and identifying inherited Make policy as the cause.
  - [x] Live macOS and Linux installs exposed identical non-canonical-origin identities;
        reinstalling with the exact recorded origin converged both platforms on the
        project-pinned distribution identity.
  - [x] A source-patched coordinator reached the exact installed Ubuntu receiver after
        an executable but broken legacy launcher had intercepted the first attempt; the
        receiver then returned authenticated typed evidence for the independent
        accepted-source authority rejection.
  - [x] Focused installer tests pass on POSIX and Windows, and exact-commit hosted
        sample composition passes its native install/uninstall/reinstall cycle on
        Windows (#241).
  - [x] A deterministic concurrent-termination regression proves a shared Windows Job
        Object is terminated and closed at most once, with no reader-thread exception
        and unchanged fallbacks (84 focused tests and 10 subtests pass, #242).
  - [x] Clean installs of one exact wheel through pip and modern uv produce the same
        framework distribution identity in both the in-process observer and the
        stdlib-only worker bootstrap: 29 focused contracts pass, and real macOS/pip
        and Linux/uv installs of `44cdbfc4` both resolve
        `sha256:0b317a5ef7f4e1adf89c17e2833c670eea98bfecf0266f9a74ae38315f425bbc`
        after excluding only `uv_build.json` (#248).
  - [x] The final macOS Python gate passes 3,304 tests with 31 expected skips after
        recording lifecycle-driver identity `sha256:af55e1a98c04fbce2bfc46c66821c4d38da68854fefa55784ad0e2eb204296c2`
        and sample-runner identity `sha256:a690835d6bfe53115c9eedebd4e7655b9e2edf4f2bd8365dab2abe6d45cfa81e`.
  - [x] The repaired install/uninstall/install cycle passes in exact-commit hosted
        sample-composition jobs on macOS, Linux, and Windows.

### [x] RELEASE-0.9-DEFECTS-003 — Resolve late cross-layer release blockers

- **Priority:** P0/P1 (newly reported update correctness plus deterministic defects
      exposed by the live durable-split qualification)
- **Release target:** 0.9.0
- **GitHub issues:** [#243](https://github.com/NVIDIA-dev/literate-ai/issues/243),
      [#244](https://github.com/NVIDIA-dev/literate-ai/issues/244),
      [#245](https://github.com/NVIDIA-dev/literate-ai/issues/245), and
      [#246](https://github.com/NVIDIA-dev/literate-ai/issues/246), and
      [#249](https://github.com/NVIDIA-dev/literate-ai/issues/249), and
      [#250](https://github.com/NVIDIA-dev/literate-ai/issues/250), and
      [#252](https://github.com/NVIDIA-dev/literate-ai/issues/252), and
      [#253](https://github.com/NVIDIA-dev/literate-ai/issues/253),
      [#254](https://github.com/NVIDIA-dev/literate-ai/issues/254), and
      [#255](https://github.com/NVIDIA-dev/literate-ai/issues/255), and
      [#256](https://github.com/NVIDIA-dev/literate-ai/issues/256),
      [#257](https://github.com/NVIDIA-dev/literate-ai/issues/257), and
      [#258](https://github.com/NVIDIA-dev/literate-ai/issues/258)
- **Conclusion:** Preserve each existing authority boundary while repairing the exact
      cross-layer mismatch. Locked generation must replay a Component-scoped Flavor
      selector only against its named node; project update must validate one complete
      prospective add/update/remove transaction rather than invalid intermediate
      subsets; public-interface edges order lifecycle work without injecting runtime
      artifacts; and empirically transient malformed generated trees retain strict
      source rejection while receiving the existing bounded fresh-workspace retry.
      Release checking for a legacy policy may admit only the sole authority-marker
      document identified by project validation; the release gate must still prove
      that its post-prepare marker is current. Tracker CI guidance must bind GitHub's
      commit filter to the inspected checkout revision rather than the literal token
      `HEAD`, which this GitHub CLI does not resolve and therefore reports as no runs.
      Portfolio verification must apply canonical-evidence rules at the evidence
      boundary without imposing them on valid product JSON, and must aggregate each
      nested Standard lifecycle root rather than treating the portfolio as legacy.
      Make must run framework-importing gate scripts through the managed runtime that
      their target already prepares. Provisional fan-out checkpoints must bind exact
      source and live-selection authority, and an explicit one-shot coding-CLI/model
      selection must retain CLI-flag provenance through the nested remote worker.
      POSIX interpreter discovery must remain one shell command so its internal
      semicolons cannot escape the outer fail-fast chain. Git LFS `files: null`
      denotes an empty current-tree manifest, while every other malformed shape stays
      invalid. A zero-exit Codex task that omits its response must retain any captured
      workspace-isolation failure instead of being mislabeled as model unavailability.
- **Implementation:**
  - [x] Share the planner's scoped-selector grammar and apply each selector to only its
        named locked Component (#243).
  - [x] Materialize and validate the complete project-update transaction once,
        retaining conflicts/local ownership and atomic rollback; add repeatable,
        conflict-only `--take-upstream PATH` decisions so dependency-closed selected
        catalog changes can commit without hand-copying between transactions, plus
        removal-only `--keep-local PATH` for retired compatibility inputs still used
        by local Component authority (#244).
  - [x] Restrict Standard build providers to exact `ARTIFACT_EXPORT` edges and package
        providers to exact `PACKAGE` edges; keep `PUBLIC_INTERFACE` in ordering and
        generation context only (#245).
  - [x] Add only `coding_cli.unexpected_output` and
        `coding_cli.non_utf8_source` to the existing bounded transient retry set; do
        not ignore, delete selectively, or admit those outputs (#246).
  - [x] Let `release check` discover the sole validated documentation-authority marker
        document when a legacy release policy predates the explicit declaration,
        without broadening prepare or admitting unrelated scope (#249).
  - [x] Resolve and validate the checkout's exact commit in the filesystem tracker
        boundary, then project that immutable revision through tracker and release
        guidance without making pure forge classification depend on Git (#250).
  - [x] Accept one strict product JSON object independent of key order, project finite
        product numbers into tagged-decimal evidence, and aggregate both nested
        Standard root reports with their exact test and SBOM members (#252).
  - [x] Invoke the changed-skill evaluator script through `RUN_PYTHON_COMMAND`, leaving
        bootstrap-Python discovery and the external evaluator command distinct (#253).
  - [x] Version and bind fan-out checkpoints to every worker's source identity/revision
        and the admitted coding CLI/model after source capture (#254).
  - [x] Carry the controller-admitted coding CLI/model as explicit remote-worker
        arguments and forward them to `run_samples.py`; environment export remains for
        subprocess authentication/configuration, not provenance (#255).
  - [x] Group POSIX Python discovery in the current shell, retaining its selected
        interpreter for later phases while making the complete fragment one operand in
        the remote command's `&&` chain (#256).
  - [x] Normalize Git LFS's version-3.8 null files manifest to an empty list before
        exact current-tree hydration verification, retaining invalid-shape rejection
        (#257).
  - [x] Reproduce #244 from Horde's exact pre-migration commit: the unreviewed
        dependent-skill adoption fails validation and leaves a byte-clean tree; prove
        canonical Flavor-name migration plus explicit reviewed catalog decisions
        complete the atomic update. Dependency-identity and retired-input regressions
        cover fail/rollback, invalid selection, success, apply evidence, and closure.
        Exact `ffc22b9b` -> `9d020023` evidence records 87 adopted files, 37 ordinary
        safe changes, four `taken_upstream` skill conflicts, one `kept_local` retired
        workflow, preserved remaining local/conflict authority, and a successful
        post-transaction validation with authority-review enforcement intentionally
        disabled because any update makes that marker stale by contract.
  - [x] Share Codex workspace-write failure classification between source generation
        and JSON tasks so preflight preserves a captured bubblewrap failure even when
        Codex exits zero without writing the requested response (#258).
- **Evidence:**
  - [x] Focused lock/selector tests prepare every node across both durable-split locks
        with its exact Component-scoped Flavor selection (#243).
  - [x] A composite update regression proves parent updates and framework additions are
        both present at the sole final-validation boundary; focused removal, staging,
        failure-injection, and rollback tests prove baseline-identical catalog
        retirement and exact restoration of files, directories, provenance, and
        lineage (#244). An isolated export of the reported derived project reproduced
        the old intermediate `generate.duplicate_flavor_alias` failure before the fix.
  - [x] A public-interface-only lifecycle graph completes with dependency ordering and
        no provider artifacts in any build plan (#245).
  - [x] Focused generation tests prove root-level and non-UTF-8 derived contamination
        are removed by a fresh bounded retry, while persistent contamination still
        fails at the exact bound (#246).
  - [x] A real-Git release regression reproduces the two-commit prepare-then-review
        sequence from #249; the reviewed marker is admitted, while explicit policy
        authority and unrelated scope-creep regressions remain green.
  - [x] Exact tracker and release-guidance regressions prove the emitted GitHub command
        selects the inspected commit. Live `bac49cdb` evidence currently falsifies the
        literal-`HEAD` command: it returns `[]`, while the exact SHA returns run
        `33679167748` (#250).
  - [x] The repaired live durable-split portfolio passes generated build, test,
        independent flow, lock, SBOM, and browser-contract verification: 15 generated
        tests, 4 independent lifecycle cases, 9 portfolio assertions, and all five
        Component SBOM members pass with `gpt-5.6-sol` on macOS (#252).
  - [x] `make skills-check` passes with Literate AI absent from the bootstrap
        interpreter and present only in the target's managed runtime (#253).
  - [x] Fifty-two remote-fan-out tests pass, including source/revision/CLI/model
        checkpoint separation, prior-format invalidation, POSIX/PowerShell selection
        propagation, incomplete-selection rejection, and an injected prefix failure
        that cannot resume after Python-discovery semicolons (#254, #255, #256).
  - [x] The canonical clean `make python-check` pass completes all 3,311 tests with
        29 expected skips after the checkpoint repair run is discarded.
  - [x] A fresh source-identity-bound Ubuntu 24.04 NVIDIA run resumes zero workers,
        preserves the explicit `codex` / `gpt-5.6-sol` selection through the nested
        worker, and passes the durable split-service portfolio: 15 generated tests,
        4 independent lifecycle cases, 9 portfolio assertions, all 5 Component SBOM
        members, and the cross-process flow. The successful workspace is removed.
  - [x] Exact-commit Ubuntu 24.04 CPU qualification reproduced the fail-fast defect:
        stale Git setup was followed by a masked `git show` error; after directly
        fetching the exact object, the same command continued with unset `run_root`
        and attempted `/remote_source_guard.py`. The grouped-fragment regression
        prevents that suffix execution while retaining successful discovery (#256).
  - [x] Git LFS 3.8.0 on macOS reproduces the exact empty-tree `{"files": null}`
        response; focused checkout-skill tests accept null, reject a non-array object,
        and retain shallow/submodule/hydration behavior (#257).
  - [x] Exact-source Ubuntu 24.04 CPU qualification reproduced Codex exiting zero with
        no response after `bwrap: loopback: Failed RTM_NEWADDR`; danger-full-access
        with the same authenticated CLI/model succeeds, and a solo workspace-write run
        reproduces the failure. Focused task and generation tests now report the shared
        isolation error while retaining generic response-missing behavior (#258).
  - [x] An authenticated Ubuntu 24.04 RTX Pro 4500 run transfers and verifies the exact
        clean source identity, resumes no checkpoint, and passes 15 generated tests,
        4 independent lifecycle cases, 9 portfolio assertions, all 5 Component SBOM
        members, and the cross-process flow; its successful workspace is removed.
  - [x] Exact-revision Linux and native Windows fan-out passes after the repair; the
        final exact commit also passes all 15 hosted Linux, macOS, and Windows jobs in
        run `33858381265`.

### [x] RELEASE-0.9-DEFECTS-004 — Close candidate-receipt and conversion late breakers

- **Priority:** P0 (the complete candidate-receipt run and newly converted projects
      exposed deterministic authority mismatches after the prior release gates passed)
- **Release target:** 0.9.0
- **GitHub issues:** [#260](https://github.com/NVIDIA-dev/literate-ai/issues/260),
      [#261](https://github.com/NVIDIA-dev/literate-ai/issues/261),
      [#262](https://github.com/NVIDIA-dev/literate-ai/issues/262),
      [#263](https://github.com/NVIDIA-dev/literate-ai/issues/263),
      [#264](https://github.com/NVIDIA-dev/literate-ai/issues/264),
      [#265](https://github.com/NVIDIA-dev/literate-ai/issues/265),
      [#266](https://github.com/NVIDIA-dev/literate-ai/issues/266),
      [#267](https://github.com/NVIDIA-dev/literate-ai/issues/267),
      [#268](https://github.com/NVIDIA-dev/literate-ai/issues/268),
      [#269](https://github.com/NVIDIA-dev/literate-ai/issues/269),
      [#270](https://github.com/NVIDIA-dev/literate-ai/issues/270), and
      [#271](https://github.com/NVIDIA-dev/literate-ai/issues/271), and
      [#272](https://github.com/NVIDIA-dev/literate-ai/issues/272)
- **Conclusion:** Preserve strict authority at each boundary while making the complete
      release flow use one consistent shape. Structured samples retain their public
      application contracts; Standard generation retains locked asset custody;
      dependency admission remains fail-closed with bounded whole-candidate repair;
      conversion executes only repository-evidenced commands over authored authority
      and can issue an explicitly retained receipt; production configuration remains
      user-owned; Git submodule limitations fail before mutation. The release planner
      and executor must resolve the same exact coding CLI/model, and the durable
      portfolio must expand into both Standard roots for planning, lock accounting,
      receipt projection, and lifecycle validation.
- **Implementation:**
  - [x] Complete the causal repairs and focused contracts tracked by #260-#269.
  - [x] Resolve the live selection before non-executing derivation planning without
        invoking preflight or the coding model (#270).
  - [x] Plan and receipt all five durable portfolio nodes across both exact root locks
        through one validated Standard-report expansion contract (#271).
  - [x] Include the dynamically imported durable portfolio authority in the explicit
        reviewed sample-runner source closure before re-pinning (#272).
- **Evidence:**
  - [x] Every individual repair through #269 passes its focused and adjacent contracts;
        the clean Python gate passes 3,335 tests with 31 intentional skips.
  - [x] A forced fresh complete run passes all 22 sample lifecycles, proving the
        functional repairs, then deterministically fails only while binding the final
        receipt because planning omitted the execution model.
  - [x] Same-model experiments make ordinary planned/executed keys identical. Exact
        durable inspection finds five unique Standard node keys and two root locks,
        while the retained manifest contains neither lock; a minimal nested receipt
        projection reproduces the masked failed-run diagnostic.
  - [x] The focused 99-test sample/portfolio suite and the uninterrupted 3,340-test
        Python gate pass with 31 intentional skips; a real non-executing plan contains
        31 unique recipes, both durable root locks, and only `gpt-5.6-sol` selectors.
  - [x] The next forced complete run crosses those corrected plan/durable boundaries
        and passes 21 samples, then exposes the same #269 import/BOM mismatch in the
        retained `self-hosting` repair policy; its exact bounded parity repair and a
        forced fresh `self-hosting` run now pass.
  - [x] Exact-commit CI passes all 15 jobs in run `33858381265`; a fresh complete
        candidate finalizes identity
        `sha256:c09196c076e8d7e161f0e6f57d399a3ca82d4200e68d4f876ee725baf50e303f`
        and promotes receipt
        `sha256:85bae95edfd9261059c5b4b593063fecf24b994ccd12a174966eb55f13d31618`,
        covering 233 tests, 110 generated tests, 54 verifier tests, and 69 assertions
        with zero failures or skips.

### [x] RELEASE-0.9-DEFECTS-005 — Repair exact-Windows qualification boundaries

- **Priority:** P0 (two consecutive hosted Windows group-one runs cannot complete the
      release gate, and the retained predecessor log exposes nine deterministic
      failures rather than an infrastructure-only delay)
- **Release target:** 0.9.0
- **GitHub issues:** [#273](https://github.com/NVIDIA-dev/literate-ai/issues/273),
      [#274](https://github.com/NVIDIA-dev/literate-ai/issues/274), and
      [#275](https://github.com/NVIDIA-dev/literate-ai/issues/275); this also supplies
      the outstanding exact-Windows evidence for
      [#242](https://github.com/NVIDIA-dev/literate-ai/issues/242).
- **Conclusion:** Preserve the production contracts and repair the boundaries that
      prevent Windows from testing them. A mocked `Popen` must use mocked process-tree
      ownership rather than passing `MagicMock.pid` into real `kernel32`; PATH-level
      coding-CLI doubles must use Windows `.cmd` launchers; and cache safety plus legacy
      migration must consume the centralized platform-native user-profile resolver
      instead of retaining direct `Path.home()` exceptions.
- **Implementation:**
  - [x] Isolate both mocked SSH timeout paths from the real host ownership primitive
        while preserving bounded termination, direct-child kill, and release checks
        (#273).
  - [x] Emit controlled Python scripts behind `.cmd` launchers on Windows while
        retaining executable shebang stubs on POSIX (#274).
  - [x] Resolve POSIX `HOME`, Windows `USERPROFILE`, and the Windows Profile Known
        Folder in `user_paths.py`; route host policy and 0.8.x migration through that
        surface and remove their policy-scanner exceptions (#275).
- **Evidence:**
  - [x] The cancelled predecessor Windows run records the precise stack overflow at
        `_processes.py:WindowsProcessTreeJob.assign`, followed by four unavailable-CLI
        failures and four `Path.home()` failures; 1,222 other tests passed before the
        run was superseded.
  - [x] One hundred two focused process, SSH, coding-CLI quota, user-path, migration,
        cache-safety, and policy tests pass locally with four intentional platform
        skips and 29 subtests.
  - [x] The exact repair commit's Windows group-one shard terminates normally, and all
        three Windows test shards plus Windows lint/OpenSpec/wheel and native sample
        composition pass on run `33770470806`.
  - [x] The complete 15-job hosted matrix passes on exact commit
        `5cf7100b1022a52127410e0da8797284be133217` in run `33858381265`.

### [x] RELEASE-0.9-QUALIFICATION-ISOLATION-001 — Close recursive-Make config leakage

- **Priority:** P1 (not a product release blocker, but a supported external `OBJ_DIR`
      must be usable for independent clean qualification)
- **Release target:** 0.9.0
- **GitHub issue:** [#276](https://github.com/NVIDIA-dev/literate-ai/issues/276)
- **Conclusion:** Preserve strict evidence-root attachment and isolate the test's
      nested Make invocation from every configuration-precedence channel it claims to
      control. Clearing only `OBJ_DIR` is insufficient because a command-line Make
      variable is also propagated through `MAKEFLAGS` and `MAKEOVERRIDES`.
- **Evidence:**
  - [x] The exact test passes normally, fails when a synthetic `MAKEFLAGS` carries an
        external `OBJ_DIR`, and the full external-root run reproduces the same empty
        fixture ledger after 3,135 otherwise passing tests.
  - [x] The fixture now clears both recursive-Make metadata variables alongside the
        direct environment binding without weakening evidence custody validation.
  - [x] The one-test falsification case passes with a synthetic inherited `OBJ_DIR`,
        and a fresh external-root gate passes all 3,343 tests from test one with 31
        intentional platform skips.

### [x] RELEASE-0.9-DEFECTS-006 — Bind installed proof to the tested source tree

- **Priority:** P0 (the installed-E2E sentinel can otherwise claim success for CLI
      bytes that the gate never installed or executed)
- **Release target:** 0.9.0
- **GitHub issue:** [#277](https://github.com/NVIDIA-dev/literate-ai/issues/277)
- **Observed behavior:** A dirty-checkout gate exported and successfully proved
      `322b1a06`, whose CLI surface was `sha256:02f4540b...`, then wrote the distinct
      uncommitted working-tree identity `sha256:f492d479...` into its success sentinel.
      Committing those bytes unchanged made the sentinel appear current and would have
      skipped the exact installed proof.
- **Conclusion:** Preserve the intentional clean-`HEAD` export, but persist the
      exported surface identity and file count that the smoke test actually consumed.
      The dirty working tree must remain stale until a later gate proves its commit,
      and reject every version-one sentinel because it may carry the invalid binding.
- **Evidence:**
  - [x] Direct identity reconstruction proves the emitted sentinel matches the dirty
        tree and differs from the exported `HEAD` tree.
  - [x] A focused flow regression with distinct working/export identities proves that
        only the exported identity becomes current; a second regression proves that a
        pre-fix version-one sentinel is never reusable.
  - [x] The exact repair commit `84bc8f6b` rejects the version-one sentinel, builds
        and installs its clean exported `HEAD`, passes the command-worker and canonical
        project smoke flows, and records version-two success for the proved 610-file
        CLI surface.

### [x] RELEASE-0.9-DEFECTS-007 — Bind debug instrumentation into source custody

- **Priority:** P0 (the advertised debug path invalidates an otherwise valid Standard
      candidate after its source identity is sealed)
- **Release target:** 0.9.0
- **GitHub issue:** [#281](https://github.com/NVIDIA-dev/literate-ai/issues/281)
- **Observed behavior:** A debug-enabled durable split lifecycle completes model
      generation, then reports the root node as `runner-failed`. The retained candidate
      binds `sha256:1cfa9fca...`, while the workspace presented to the strict local
      registry is `sha256:cad66bda...`; the only extra files are the framework-owned
      spec-map sidecar and Python runtime helper.
- **Conclusion:** The registry is correctly enforcing immutable custody. Inject
      framework debug files before generated-file collection so metadata validation,
      optional source indexing, CAS records, and Standard registration all bind one
      complete tree. Do not exempt diagnostic files from source identity.
- **Competing hypotheses:** A model race or malformed generated cache implementation
      is contradicted by the exact framework-owned file delta and by a no-debug durable
      run passing all 28 lifecycle tests and four independent verifier cases.
- **Evidence:**
  - [x] Exact retained-tree comparison identifies only
        `source/.literate/spec-map.json` and `source/litai_debug.py` outside the sealed
        seven-file candidate.
  - [x] A deterministic coding-CLI regression proves returned files and the physical
        workspace have one identity with both debug artifacts present.
  - [x] Focused coding-CLI, spec-map, cached-source, and Standard lifecycle tests pass,
        followed by a fresh debug-enabled durable split lifecycle.

### [x] RELEASE-0.9-DEFECTS-008 — Make the durable cache schema an exact public contract

- **Priority:** P0 (fresh generation can accept two locally valid but mutually
      incompatible implementations, making the release candidate nondeterministic)
- **Release target:** 0.9.0
- **GitHub issue:** [#282](https://github.com/NVIDIA-dev/literate-ai/issues/282)
- **Observed behavior:** A fresh debug-enabled portfolio passes Standard generation,
      custody, build, test, and acceptance, then its first real collection returns
      `failed`. The cache generated `snapshot_id TEXT`; the collector generated
      `INTEGER PRIMARY KEY AUTOINCREMENT`, omitted the key, and hit an `IntegrityError`
      on its first metric foreign key.
- **Conclusion:** The projected write capability names columns but leaves their types
      and DDL owner implicit. Make the cache provider the sole migration owner, define
      exact SQLite affinities/nullability/keys/references, and verify the migrated
      schema in deterministic Python before executing generated peers.
- **Competing hypotheses:** Debug-helper interference, corrupt fixture data, and a
      SQLite race are contradicted by a single-thread exact-candidate reproduction. An
      earlier text-key collector generated from the same recipe publishes successfully
      against the same cache and fixture.
- **Evidence:**
  - [x] The retained database records `IntegrityError`, one collecting row with a null
        key, zero metrics, failed retry state, and no current snapshot.
  - [x] Swapping only the incompatible collector in a minimal reproduction changes
        `failed` to `published` with two metrics.
  - [x] Fresh generation chose the exact schema in both Standard roots and passed
        initial publication, rollback/retry exhaustion, and single-winner concurrency.
        The next failure isolated an old verifier fixture's undeclared `selected`
        state; substituting only the public active `running` state reclaimed the exact
        expired lease and published two metrics with one upstream request.
  - [x] Schema-verifier and adjacent portfolio contracts pass. Fresh generated and
        accepted cache, collector, API, and frontend artifacts then pass the complete
        independent flow after correcting only the verifier's stale state literal:
        initial publication, two failed attempts and retry exhaustion, one-winner
        concurrency, expired-lease recovery, idempotent repeat, and restarted readers.

### [x] RELEASE-0.9-DEFECTS-009 — Preserve native Windows fan-out command dispatch

- **Priority:** P0 (both private Windows release workers fail before exact source
      checkout or generation)
- **Release target:** 0.9.0
- **GitHub issue:** [#284](https://github.com/NVIDIA-dev/literate-ai/issues/284)
- **Owner:** remote sample fan-out SSH transport boundary
- **Observed behavior:** Exact Git-backed `durable-split-service` fan-out reaches both
      Windows 11 workers, but PowerShell reports that `bash` is not recognized. The
      controller has already constructed an encoded PowerShell receiver and then wraps
      it in `bash -lic` through its local `_ssh_arguments()` shim.
- **Conclusion:** Windows workers are not required to install Bash. The shared SSH
      adapter has carried an explicit `login_shell=False` native-Windows contract since
      `25bc2666`, and hardware probing applies it successfully. Fan-out predates that
      parameter and drops both the platform shell choice and the worker's configured
      SSH-compatible transport. Route every fan-out SSH operation through the worker's
      platform and transport while retaining `bash -lic` for POSIX PATH discovery.
- **Competing hypotheses:** Authentication and DNS are contradicted by current typed
      probes and successful raw native PowerShell on both hosts. An invalid encoded
      payload is contradicted because the wrapper fails while resolving `bash`, before
      PowerShell receives it. Installing Git Bash would mask the violated Windows
      contract and add an undeclared prerequisite.
- **Falsification:** If the unchanged encoded receiver fails when sent directly through
      the same SSH endpoint, or if fan-out still emits `bash -lic` after platform-aware
      argument projection, this theory is wrong.
- **Implementation:**
  - [x] Carry the complete Worker into fan-out SSH argument projection, use its declared
        transport, and disable login-shell wrapping only for Windows.
  - [x] Apply the same projection to Git-source execution, working-tree staging and
        execution, and post-run workspace probing.
- **Evidence:**
  - [x] Both independent Windows endpoints return `LITAI_NATIVE_OK` for a raw
        noninteractive PowerShell command sent without Bash.
  - [x] Focused contracts pass and content-addressed working-tree runs on both Windows
        workers advance beyond remote shell dispatch and bootstrap. Git-mode source
        checkout is independently blocked by the deferred credential lifecycle in
        #286, not by Windows command projection.

### [x] RELEASE-0.9-DEFECTS-010 — Make coding agents part of the universal OS toolchain

- **Priority:** P0 (a reachable worker can pass bootstrap and fail only when the
      explicitly selected coding agent is invoked)
- **Release target:** 0.9.0
- **GitHub issue:** [#285](https://github.com/NVIDIA-dev/literate-ai/issues/285)
- **Owner:** `os-base` and `os-*` Flavor authority, host installer, and remote-worker
      bootstrap
- **Owning ADR:** [ADR 0033](../../decisions/0033-os-base-universal-toolchain.md)
- **Observed behavior:** Native `make install` SBOMs declare Python, Git, and Git LFS,
      while `detect-before-install` separately hardcodes Node, build tools, and a
      one-of coding-agent probe. The Windows NVIDIA worker therefore completed native
      PowerShell dispatch and framework setup, then failed because the controller's
      explicit `codex` selection was absent.
- **Conclusion:** Coding agents are toolchains. Make `os-base` own universal logical
      capabilities and their provider alternatives; make each concrete OS Flavor own
      only native package names, manager commands, and exact OS/architecture artifact
      realizations. Both installation entrypoints compose those same documents.
      Explicit `CODING_CLI` selection must be exact; when none is explicit, any
      installed supported provider satisfies the group and the declared default is
      installed only if the group is empty. Authentication remains separate state.
- **Competing hypotheses:** A worker-only Codex install would clear this one symptom
      but leaves the same failure for Claude, Cursor Agent, or OpenCode. Treating all
      providers as mandatory would waste host state and contradict the existing
      provider-selection contract; the invariant is one exact selected realization,
      not simultaneous authentication to every service.
- **Falsification:** If both install paths already consume one declarative capability
      source, or a worker with an explicit absent provider is rejected or provisioned
      before generation, the duplicate-authority theory is wrong.
- **Implementation:**
  - [x] Add the `os-base` Flavor and logical CycloneDX toolchain SBOM; keep language,
        build, accelerator, and authentication requirements outside it.
  - [x] Move tuple realization SBOMs beneath their owning `os-*` Flavors and compose
        base capability semantics with exact OS/CPU/GPU package or artifact details.
  - [x] Make `make install` and `detect-before-install` use the same parser, probes,
        consent boundary, selected-provider install, and unsupported-tuple inventory.
  - [x] Pass the controller's exact coding-agent selection into remote bootstrap and
        retain executable/path evidence before generation.
- **Evidence:**
  - [x] Contract tests cover base/OS closure, all four providers, explicit selection,
        default selection, decline, install/re-probe, archive integrity and traversal,
        unsupported tuples, and no credential mutation.
  - [x] macOS, Debian Linux, native Windows CPU, and native Windows NVIDIA runs prove
        preflight selects or provisions the requested provider before generation.
        Both Windows hosts now pass base plus selected JavaScript/Make bootstrap and
        reach live model resolution; after host authentication was repaired, the
        native Windows NVIDIA worker provisioned the managed Codex runtime and passed
        the complete durable portfolio.
  - [x] The CPU build exposed a final platform-path edge: generated Make recipes used
        an unquoted `$(LITAI_LANGUAGE_TOOL)`, splitting the manager-proven
        `C:\\Program Files\\nodejs\\node.exe` path. A direct GnuWin32 Make/Git Bash
        experiment proves `"$(LITAI_LANGUAGE_TOOL)"` succeeds. Skill version 1.6.2 now
        requires that exact form, and deterministic Python admission rejects the
        unquoted form before spending a builder repair cycle.

### [x] RELEASE-0.9-DEFECTS-011 — Close temporary SQLite fixtures on Windows

- **Priority:** P0 (the exact Windows CI shard fails after 1,255 passing tests)
- **Release target:** 0.9.0
- **GitHub issue:** [#287](https://github.com/NVIDIA-dev/literate-ai/issues/287)
- **Observed behavior:** Four durable schema contract tests finish their assertions,
      then Windows rejects `TemporaryDirectory` cleanup with sharing violation 32 for
      each fixture's unique `cache.sqlite3` file.
- **Conclusion:** `sqlite3.Connection.__exit__` commits or rolls back the transaction;
      it does not close the connection. The test-local reference therefore remains
      live during directory cleanup. POSIX unlink semantics mask the leak. Close every
      fixture connection explicitly while retaining transaction boundaries; do not add
      sleeps, retries, or ignored cleanup errors.
- **Evidence:**
  - [x] Exact CI run `33804871632` records four identical Windows sharing violations
        and no assertion failures; 1,255 adjacent tests pass.
  - [x] A minimal native Windows control reproduces the locked file immediately after
        connection context exit, while explicit `close()` releases it.
  - [x] All 16 durable portfolio contracts and Ruff checks pass after deterministic
        closure; production schema inspection already closes in `finally`. The
        uninterrupted local gate then passes 3,341 tests with 30 expected skips.
  - [x] Exact run `33836023512` passes all three native Windows test shards.

### [x] RELEASE-0.9-CUT-001 — Qualify and publish 0.9.0

- **Priority:** P0 (the release is the current user-directed outcome)
- **Release target:** 0.9.0
- **Direction:** Finish the exact-commit gates, cut the release line, publish 0.9.0,
      and verify the public tag/release before returning to compatibility work. Direct
      compatibility with 0.8.x is desirable but explicitly non-blocking for this cut.
      After 0.9.0 is published, create a 0.8.4 compatibility patch by cherry-picking
      the critical bounded fixes that make the documented forward migration easier;
      track its installed-wheel migration proof under RELEASE-017 / #251.
- **Implementation:**
  - [x] Enter authorized `main_state: pre-release` for target `0.9` and record the
        resulting documentation-authority identity.
  - [x] Commit and push the final remote-qualification repairs, then bind every gate
        to that exact immutable commit.
  - [x] Require green exact-commit hosted CI and the reachable private-worker
        qualification, including native install/uninstall/reinstall evidence.
  - [x] Run `release plan`, `prepare`, review/commit, and `release check` on the
        generated `release/0.9.x` line.
  - [x] Publish with explicit external-write authorization and run the independent
        `verify-published` check before advancing `main`.
- **Evidence:**
  - [x] `litai release state` reports pre-release target `0.9`; an explicit 0.9.0
        dry-run plan now succeeds and identifies the missing `release/0.9.x` line.
  - [x] `litai project documentation-review . --record` records the post-transition
        authority identity and project validation accepts it.
  - [x] Final authority commit `60ecf57d` passes all 15 jobs in hosted run
        [`33867454424`](https://github.com/NVIDIA-dev/literate-ai/actions/runs/33867454424);
        the completed native-worker evidence is recorded under the owning 0.9.0
        work items above. Prepared commit `fedda1a7` passes the exact local release
        gate (3,377 Python tests with 30 expected skips, all 22 samples, and 233/233
        conformance tests) and yields prepared identity
        `sha256:cc2708538223a4d5c0ec5664e404d957a8b0c9cfe2a580249af4775ae06ea2e2`.
        Publication receipt
        `sha256:11104a5da1dcd02dfd8744ec05ebf2b49cb63a6e64535787d4dd87d4cf04a930`
        and independent verification
        `sha256:131b817a2058b2b00e6ed1e2c5664a04b5a4eabdc15aff422e6e169dee7a5ad5`
        prove the annotated tag, release line, and public
        [GitHub release](https://github.com/NVIDIA-dev/literate-ai/releases/tag/v0.9.0)
        select `fedda1a7`. The downloaded wheel reports 0.9.0, has no broken
        requirements, and matches published SHA-256
        `cf0a8dffbe85bec6f6ff08072f457adebdff72c2ea06fa0ebee4ec3d0e43946a`.

### [x] RETAINED-LIBRARY-BRIDGE-001 — Bind qualified native libraries into retained build graphs

- **Public importer admission completed:** `project retained-cargo admit` now composes
  current provider/archive verification, transactional package materialization,
  complete consumer and external-input custody, measured Cargo/Rust/gate tools,
  locked metadata verification, every reviewed retained gate and the independently
  reviewed per-target positive test inventory. A separate exact reviewed source-
  retirement declaration names sorted importer roots; admission requires those roots
  already absent, refuses overlap with authored after-state or package destinations,
  and requires explicit host-execution and source-retirement acknowledgements. It
  never deletes source. The canonical admission receipt binds provider qualification,
  binding, workspace plan, gate policy, test inventory, source retirement, captured
  consumer inputs and every successful command observation. The 120-test focused
  retained-Cargo regression passes, including fresh absent-package archive custody,
  real offline registry/Git and external build-script inputs, real Cargo executable
  attribution, source/tool/input drift, foreign-state preservation and receipt
  round-tripping. Schema-catalog and wire-version suites add 37 passing checks; lint
  and formatting pass. Hosted exact-revision qualification remains the merge gate.

- **Native capture size repair (in progress):** Hosted run `35059606583` fails one
  macOS/Python 3.14 retained-Cargo standard-harness test at the native-file capture
  boundary's 128 MiB per-file ceiling. The local graph includes inspector libraries
  such as `libLTO`; the hosted exception does not identify which image exceeds the
  ceiling. Replace native-only in-memory byte retention with bounded streaming
  SHA-256 custody, allowing at most 512 MiB per image and 2 GiB aggregate while
  preserving exact content, file identity, parent and loader-alias checks. Keep
  generation-authority limits unchanged. Require a real file over the old limit,
  boundary/aggregate/mutation refusal, native Cargo execution and fresh hosted
  qualification. Do not waive or omit inspector dependencies to pass the fixture.

- **Native repair live evidence:** The complete real retained-Cargo standard-harness
  test passes in 745.252 seconds with the streaming custody implementation: seven
  reviewed test targets use dynamic Rust linkage and current native dependency guards.
  This focused native pass does not close installed-wheel or final hosted gates.
  The separate resumed baseline at `c7dac9a1` completed 4,170 tests in 14,687.225
  seconds with seven skips and no failures; its runner deliberately returned exit 2
  and requires a fresh run from test one for release evidence. The local volume
  then had only 4.8 GiB available, so no new full local build ladder was started.
  Hosted run `35069594227` qualifies published combined revision `4c8a4b07` and
  remains the active exact-revision gate.

- **Native capture repair evidence:** Native-only custody now retains immutable
  streaming digests and byte counts. Generation-authority byte retention and limits
  are unchanged. The 58 native custody, dependency graph, Cargo runtime/build-output,
  pinned-input and version-authority tests pass in 9.023 seconds with no skips.
  Coverage includes an actual 128 MiB + 1 byte sparse file, at-most-1 MiB reads,
  exact boundaries, growth during reads, aggregate accounting, duplicate references,
  changed bytes, same-byte replacement, parent replacement and loader aliases.
  The pre-change diagnostic identified the local graph's largest image as a
  76,699,312-byte `libLTO.dylib`; it was stopped after identifying that graph,
  without treating the partial run as a test pass. Repaired full native Cargo
  standard-harness execution and hosted qualification are still running/pending.
  Lint, formatting, OpenSpec, repository layout, skill admission and full
  documentation rendering (121 diagrams / 547 Markdown files) pass.

- **Windows streaming follow-up:** PR #441 run `35082166004` reached all 2,520
  tests in Windows shard 3 and exposed one same-size mutation that Windows did
  not report while the reader handle remained open. The custody primitive now
  snapshots the streamed descriptor, closes it, and only then compares the named
  path so deferred Windows timestamps participate in refusal. All 15 focused
  native-file tests pass locally; fresh hosted Windows qualification remains open.

- **Positive Cargo test attribution (locally verified):** Match machine-readable Cargo
  test artifacts to the entire reviewed workspace target set, then compare each
  libtest binary's discovered and passing case names with reviewed expectations.
  A real protocol probe confirms that explicit `--all-targets` includes bin,
  example and bench targets whose metadata `test` flag is false; filtering that
  flag would omit coverage. Custom harnesses can exit zero without test results
  and must not gain admission through aggregate-count heuristics. Preserve original
  ordered gates and bind binary custody, per-target observations and complete
  current inputs into durable evidence before exposing consumer admission.
  The artifact matcher and strict libtest observer are locally verified by 39
  target-graph, execution-input, execution and observation tests. Native fixtures
  cover inactive/active required features, false test flags, empty targets, equal
  case names in different binaries and custom-harness zero exits. Missing or
  duplicate artifacts, foreign output paths, ignored/filtered cases and incomplete
  named results refuse. The reviewed, versioned test inventory binds the importer,
  workspace-plan identity and gate-policy identity to exact per-target case names.
  It covers every selected target, represents empty targets explicitly and
  requires positive cases overall. Binary discovery cannot author its own expected
  inventory; a changed target/case set needs current review without requalifying
  the provider merely for consumer-source edits.
  The versioned inventory and read-only authority reader now pass 12 focused
  inventory/observation tests, including exact-byte review, project/plan/policy
  substitution, omitted targets, changed cases, malformed fields, bounds and
  symlink refusal. Native artifact selection uses the same target-selection
  helper. Internal consumer execution now accepts matching reviewed test authority,
  preserves every original gate and compiles all targets into fresh owned output
  with the reviewed target/features. It captures every binary before per-target
  list/run and rechecks the full set, inventory, measured tools and consumer inputs
  at process boundaries. The 42 focused tests pass, including real Cargo execution
  across seven standard-harness targets, zero-exit custom-harness refusal, fresh
  compilation, current/other binary mutation and inventory/session mismatch.
  The runtime extension passes 46 focused tests: it captures the measured
  compiler's target-library directory before compilation, then generated loader
  directories before test execution, binds their identity and rejects file drift.
  Seven native standard-harness targets pass with dynamic Rust runtime linkage.
  A separate authored dynamic-library probe on macOS reproduced an unconfigured
  loader failure (exit -6) and passed both sum/overflow cases with generated and
  compiler library paths (exit 0); all 12 retained output hashes were verified.
  This probe is diagnostic evidence, not a consumer admission receipt.
  Next, qualify caller-supplied runtime paths, system/shared-cache loader authority,
  paths named by build-script runtime values and arbitrary external build-script
  inputs, then finalize durable consumer receipts. Public admission remains open.

- **Build-script environment projection (locally verified):** Direct retained-Cargo
  test binaries now receive their own package's checked `rustc-env` output. The
  executable authority binds these values; malformed, oversized, foreign or
  conflicting output refuses, and package-directory overrides are rejected.
  The 35-test regression passes, including seven native standard-harness targets with
  a runtime variable lookup checked against its compile-time value. Package
  isolation, empty values, Windows key aliases and aggregate limits are covered.
  Seven focused projection/binding tests also verify that empty process values are
  accepted while NUL-containing values and invalid environment names refuse.
  This projection does not capture files merely named by variable values;
  complete runtime authority and durable admission remain open.

- **Generated runtime data (locally verified):** The consumer test runner now
  captures complete recursive `OUT_DIR` trees from the checked compilation stream,
  binds their identity to each executable, and rechecks bytes, directory entries
  and physical parents around every list/run. Only known packages and safe,
  disjoint output trees beneath the fresh compilation directory are accepted.
  The 45-test regression passes, including native nested-file reads and refusal
  after a test-discovery process changes the data. Nine focused capture tests also
  cover missing paths, links, same-byte replacement, parent replacement and shared
  entry/byte/root bounds. External script inputs and complete native runtime
  authority still require qualification before durable consumer admission.

- **Foundation qualification (`7815d2bf`):** Fresh full Python qualification
  completed from test one: 4,967 tests run, 33 skipped, no failures, 5,387.962 seconds.
  The source stayed clean, the checkpoint was removed, and both retained outer
  runner logs matched their recorded byte counts and SHA-256 identities. The
  terminal ledger is `20260914T113911Z-76cb56`; [PR #400](https://github.com/NVIDIA-dev/literate-ai/pull/400)
  records this result alongside its installed-wheel and 15-job hosted CI passes.
  This foundation evidence does not qualify later consumer changes or the combined
  tree with the subsequently landed worker changes; those gates run separately.

- **Host runtime closure (in progress):** The existing portable native dependency
  observer now accepts explicit library search roots and routes them to ELF, PE and
  Mach-O observation. Mach-O runtime-name resolution retains ambiguity refusal;
  all 68 dependency-observer tests pass. The real macOS dynamically linked Cargo
  fixture yields 608 components and 7,162 edges, including the generated provider,
  Rust standard library and 597 unmaterialized Mach-O image UUID records. Retained
  bytes verify against closure
  `sha256:04324c75b4a1710ddf7d1e3fb2987a02ffe1ff769ba962f14134c88a6c64e66c`.
  Windows PE observation now accepts an explicit execution environment, snapshots
  case-insensitive keys, and resolves `SystemRoot`/`PATH` without ambient fallback.
  Missing roots, key aliases and unsafe explicit paths refuse before inspection.
  All 72 dependency-observer regression tests pass; five focused environment tests
  also verify preservation of the default caller's observation-time host lookup.
  These simulate Windows selection; native Windows qualification remains required.
  Native observers now also accept an explicit, bounded artifact-file selection.
  The complete 79-test observer regression passes, including original-path
  selection, unchanged default discovery and missing/linked/foreign/wrong-format
  refusal. A native macOS probe observes the original Cargo test binary in place,
  retaining 608 components and 7,162 edges under graph identity
  `sha256:57201e28e4c657d1c3625a01052fe8849046bdbd86949937884894ea02c38a23`.
  The 1,927,724-byte graph, original binary digest and exact-path component were
  independently verified; generated provider and Rust standard libraries remain
  present. This avoids copying the executable or scanning unrelated Cargo outputs.
  Materialized native-file custody now binds recorded hashes to copied observation
  bytes, physical files/parents and complete Mach-O loader-link chains. The
  87-test regression passes; nine focused custody tests also cover shared aggregate
  budgets, duplicate-file references, same-byte replacement and parent/link drift.
  The native graph captures 81,483,752 bytes, 42 physical nodes and nine loader
  paths under custody identity
  `sha256:b8cac43f6db097221781b25746519668d170a779977e88d80d7f0c34198dd12f`.
  The initial 64 MiB file limit refused the inspector's 77 MB `libLTO.dylib`;
  the final 128 MiB file/256 MiB total limits capture the actual nine-file set.
  All 597 unmaterialized components remain explicit and separately unqualified.
  A composed native-dependency guard freezes its selection and re-observes the
  whole graph around materialized-file checks. The 92-test regression passes;
  changed system-image UUID records, dependency edges and file bytes refuse.
  The real Rust diagnostic passes both dynamic sum/overflow cases through guarded
  discovery/execution, with all four process-output files verified against their
  hashes. Native execution identity:
  `sha256:2afa0e009503c52b01acb6cffbb666ae17dd2dd419b7405bca97073f090910e7`.
  A fresh re-observation reopened that same identity; the exact graph and frozen
  selection bytes are retained alongside the four process outputs. All six
  retained artifacts match their recorded byte counts and hashes.
  This remains diagnostic proof; complete consumer environment binding and durable
  admission are still open.
  Next, compose this observed closure with process-time binary/input custody and
  durable consumer receipts, including explicit execution-environment resolution
  on every host. Directory hashes and package declarations do not substitute for
  native dependency evidence; the diagnostic fixture is not admission authority.

- **Consumer wheel qualification (`a98277dd`):** All three installed-wheel evidence
  nodes passed. The retained logs, canonical manifest and wheel bytes were verified:
  wheel `sha256:076f9f63c91e45a6674de49ed3c149e461365373b23346c9449c90231b81aaa0`
  (2,742,019 bytes), installed Standard distribution
  `sha256:d78fbbe22fbb0e2261362df46deb08df0ada0e07c9c4cb11048efb4dce10bca7`
  (861 members). This qualifies the captured-runtime candidate; the later external
  input policy and native observer extension need their own complete gates.

- **Consumer full Python qualification (`a98277dd`):** A fresh run from test one
  passed 5,018 tests with 33 skips in 5,197.666 seconds. Ledger
  `20260914T130701Z-df4724` closed at `2026-09-14T14:33:47.108Z`; exact clean
  revision, checkpoint removal and both retained outer output hashes were verified.
  The stdout is 3,487 bytes with SHA-256
  `1f0e575689d1d4d874a5a4d37da242bee494e7e9593c20917300d6819403e5d0`;
  stderr is 8,655 bytes with SHA-256
  `6c1d07a6f679f2b9c622e9ff537bd5af718e1a7aba2e378b605aab3ab0e072c7`.
  Intentional nested failure-test diagnostics are not outer-gate failures.
  This qualifies the combined consumer-runtime candidate locally; exact-current
  hosted CI remains required before landing PR #400.

- **Consumer input wheel qualification (`172a4e63`):** All three installed-wheel
  nodes passed in ledger `20260914T141205Z-954694`, closed at
  `2026-09-14T14:28:26.050Z`. The exact clean revision, both retained output files,
  canonical manifest and wheel bytes were verified. Wheel:
  `sha256:41eb82601fb7dc1506af525ad5730b3d3dd6832daa8fbbd206972bc84d32ad36`
  (2,746,566 bytes); installed Standard distribution:
  `sha256:213db4e3633b6368351d8bffdc276de96d6a9efc9f87437ccb1fa744fe79c786`
  (863 members). This adds packaged qualification for external input policy,
  build-script environment projection and generated-output custody. Subsequent
  explicit native artifact selection, native-file custody and re-observation are
  qualified separately below. This wheel result is not the full release gate.

- **Native guards in internal Cargo test execution:** Each exact target now binds
  a native graph/file guard into process executable authority and re-observes it
  around discovery and execution. Fourteen focused tests pass, including changed
  graph refusal after discovery. The current-code real standard-harness fixture
  passed all seven targets with dynamic Rust linkage (one integration test,
  1,334.461 seconds). Source hashes were unchanged throughout that run; its retained
  output was verified. This cost includes fresh native inspection at every guard.
  The initial broader integration run predates the callback-binding fix and remains
  separate evidence. Complete loader-environment coverage and durable importer
  admission remain open.

- **Explicit macOS loader paths:** Library/framework override and fallback path
  controls now receive the composed Cargo process environment, including measured
  Rust runtime directories. The current 94-test focused batch and the real
  seven-target dynamic Rust harness pass (one integration test, 1,266.264 seconds).
  Source hashes were unchanged throughout the native run. Complete dyld authority
  and durable consumer admission remain open.

  The loader-path projection now reaches application-seed traversal and retained native
  re-observation. Inspector dependencies keep their sanitized context, including
  when applications share transitive images. The current 93-test observer/custody
  batch passes. Two live fixtures prove different execution under library/framework
  overrides; the full native observer selects the corresponding replacement and
  omits the original path. Both retained graphs and selections were hash-verified.
  Library guard identity:
  `sha256:7faa502276386742739ca67d184e3bc1d251731e4ea893cc14e532265b116a7e`;
  framework guard identity:
  `sha256:69867281504389995068bb8305adf5ef2e2c7c4753e1f6a7ae50d709f3d76628`.
  These four path controls do not establish complete dyld policy, embedded loader
  configuration, all image compatibility/security rules or durable admission.

- **ELF direct import selection:** Imports containing a slash now bypass the
  loader cache and explicit library roots. Absolute imports and both `$ORIGIN`
  spellings select the direct image; relative imports and unmodeled tokens refuse.
  Four regression tests exposed the prior behavior and now pass with a 20-test
  focused observer/custody batch. This is locally tested selection logic; native
  Linux qualification, `RPATH`/`RUNPATH` ordering and inheritance, actual loader
  environment and secure-execution authority remain open.

- **ELF dynamic path tag precedence:** `RUNPATH` suppresses `RPATH` regardless of
  tag order, including an explicitly empty `RUNPATH`. Nonempty path strings with
  empty directory entries refuse instead of silently dropping the cwd dependency.
  Four new tests reproduced nine failing cases; all pass in the 23-test focused
  batch after correction. Inherited path context, environment ordering and native
  Linux qualification remain open.

- **ELF inherited startup paths:** Each executable seed now retains its own
  first-visit dependency traversal. `RPATH` follows children with the declaring
  image's `$ORIGIN`, while `RUNPATH` remains direct-only and suppresses ancestor
  paths for that image's imports. Shared application/inspector images keep separate
  contexts; interpreter dependencies do not inherit application paths. Six focused
  tests cover those cases and inspected empty `RUNPATH` presence; the full 30-test
  observer/custody batch passes. Actual Linux environment ordering, loaded-object
  aliases/interposition, secure execution and native qualification remain open.

- **Explicit Linux loader environment:** `LinuxLoaderPaths` projects a frozen,
  bounded absolute `LD_LIBRARY_PATH` into runtime traversal after inherited
  `RPATH` and before direct `RUNPATH`. Inspector and dual-role seed contexts stay
  separate. Colons and semicolons retain order; implicit cwd entries, dynamic
  tokens, other `LD_*` controls and `GLIBC_TUNABLES` refuse. Explicit observation
  no longer treats arbitrary supplied library roots as loader fallback paths.
  All 52 focused Linux/macOS observer and custody tests pass, including immutable
  re-observation and portable dispatch. Cargo now passes its composed Linux
  environment, including measured Rust library directories and package overlays,
  to this guard. The integrated 53-test batch passes on macOS, including native
  drift refusal and platform-conditional caller assertions. Native Linux
  execution, cache/hardware-capability fidelity, aliases/interposition and secure
  execution remain open.

- **PR #400 landed:** Merge `143c268914e7168f5ded3e1271b08cefd71c2ad4`
  retains the exact tree of qualified head `a98277dd`. All 15 hosted jobs passed
  workflow `34856975448`, attempt 2; the Windows installation prerequisite and
  cancelled Ubuntu sample job passed the same-head retry. The 5,018-test fresh
  local suite and installed wheel bytes were reverified before merge. This lands
  the retained-Cargo foundation, not full #380 admission or ADR 0041 containment.
  The refreshed contribution sweep remains not ready, with 11 included open items
  and 23 unclassified branch/worktree entries at that snapshot; all were preserved.

- **Native Linux loader semantics:** The configured x86-64 worker passed the
  sample-worker prerequisite profile without installation and with a valid clock
  check. Six authored C cases prove inherited `RPATH` precedence, non-inherited
  `RUNPATH` refusal, environment-selected transitive libraries and absolute import
  stability under `LD_LIBRARY_PATH`. All 52 exported source, binary and command
  output files were verified against their manifest; the 25,153-byte archive has
  SHA-256 `66c129a229613b0c76eddb2e8d8a6494dcc2ddb2e16d6cf8a08d2b027ae2b217`.
  These are native fixture semantics, not whole-framework source or installed
  retained-Cargo consumer admission. Private worker configuration remains outside
  the repository, and original Rust promotion source remains retained.

- **Original-source SDK contribution scope:** Issue #407 and stacked reviews
  #408, #409 and #410 are included in 1.1. Their byte-transfer, authored build
  recipe and policy/cache composition foundations do not yet establish generated
  consumer imports, independent ABI/API acceptance, packaging or fresh-worker
  application execution. Reported SDK qualifications still require review at the
  eventual integrated head. The current sweep reports 15 included open items and
  20 unclassified branch/worktree entries; every branch/worktree is preserved.

- **Linux framework source qualification:** Exact commit `5b9b9b92` and tree
  `be5ad59ebd62c089b0e09c8780c089c94583d1e9` were materialized through the Git
  checkout helper after verified shallow Git transport. A managed Python 3.12
  runtime ran 44 focused checks: 42 passed, while two real Cargo cases refused
  target drift. Retained Cargo 1.75 metadata names the inferred library
  `test-protocol`, whereas the reviewed fixture expects `test_protocol`.
  The fixture now explicitly declares its `[lib]` name, keeping production
  comparison strict. The failed run and byte-verified command archive remain
  retained; qualification of the corrected source and native execution remain
  required. No source retirement or consumer admission follows from this repair.

  Corrected commit `0efd95d1` passes all 44 focused Linux checks. Its eight native
  execution cases stop at compiler runtime capture: the distro supplies two
  regular shared libraries through relative file symlinks. Explicit compiler-only
  alias custody now retains those links and external target bytes, with physical
  file/parent and chain revalidation; generated outputs still reject aliases.
  Local regression initially exposed missing same-byte and parent replacement
  checks, which are now bound. The build-script fixture also uses Cargo's older
  supported single-colon directive syntax. Corrected native qualification remains
  required; both failed exact-source runs and all imported evidence are retained.

  Commit `02847a4e` passes the expanded 61-test Linux batch. Native compilation
  proceeds, but post-build runtime capture still refuses the distro aliases because
  that capture combines compiler and generated directories. Alias permission is now
  restricted to the selected compiler root in both captures; the combined byte and
  entry budgets remain shared, and mixed-directory regression preserves generated
  symlink refusal. Native execution qualification remains pending.

- **Linux retained-Cargo source qualification (`ab114d06`):** All 62 focused
  checks and eight real native execution cases pass without skips. The seven
  standard-harness targets execute with dynamic Rust linkage, and binary, data,
  runtime-file and graph drift refusals pass. The configured worker's inherited
  loader path contains an implicit cwd entry, which correctly refused; this
  qualification explicitly sets `LD_LIBRARY_PATH` empty before the framework
  prepends its captured directories. The worker configuration is unchanged.
  The imported 6,249-byte evidence archive has SHA-256
  `b08a94f2191ecf94eefc6594ec972a5d52d3f8d0c4dc8334096ae2c95d514af9`.
  This is source regression evidence, not installed-wheel or consumer admission.
  Installed-wheel qualification remains active. The fresh full suite stopped at
  test 38 because neutral recipe composition attempted live CUDA preflight on a
  GPU host without `nvcc`. The neutral suite now binds authored fixture stack
  documents and explicitly composes both CUDA samples on CPU hosts; real sample
  execution keeps its live hardware/tool preflight. Corrected full qualification
  remains required.

- **Loader foundation wheel (`ec3ace35`):** All three installed-wheel nodes passed
  ledger `20260914T162305Z-070e97`, closed `2026-09-14T16:40:43.714Z`.
  Clean source, canonical manifest and retained output/wheel bytes were verified.
  The 2,753,366-byte wheel has SHA-256
  `622104c392366be20a96015cb328e68f15f0832c674624018d3dff82987f8535`;
  installed Standard distribution is
  `f7ddd1e8ca1c5c9b83d53c53f96fe19fdda60473d12e4de611fcaabbd06d568d`
  (866 members). The ledger explicitly marks its temporary smoke workspace pruned.
  This predates the inherited ELF context and Linux environment work above; the
  fresh full Python suite for the same frozen revision remains in progress.

- **Direct native observer root validation:** Linux and Windows constructors now
  use the same bounded absolute-root validator as portable and macOS entry points.
  The expanded regression exposed six refusals missing in the original code
  (relative paths, parent traversal and 129 roots on each adapter); all pass after
  the fix, along with the 81-test dependency/custody batch. This closes direct API
  bypasses without claiming full loader-environment or consumer admission coverage.

- **Native custody wheel qualification (`5dfe99d2`):** All three installed-wheel
  nodes passed in ledger `20260914T144058Z-01394d`, closed at
  `2026-09-14T14:57:43.286Z`. The exact clean revision, retained logs, canonical
  manifest and wheel bytes were verified. The 2,750,627-byte wheel has SHA-256
  `9f584977b8a4bd266275e3bcf0a21b1e2b0a8732051080ea02e7fcf0ded0ed2b`;
  its installed Standard distribution is
  `sha256:1b9a83172e474fd68046786883e012ca247b5caf182a6eb3fd10a3ff69f91aee`
  with 865 members. The fresh full Python gate is still running. This packages the
  native guard; integrating it into actual consumer test execution, complete loader
  authority and durable admission remain open.

- **Reviewed external directories (locally verified):** Importing gate policy
  names optional environment variables for complete external input trees. Host
  paths remain in explicit execution configuration; selected directories and bytes
  bind each consumer run. Disjoint, present, safe directories and entry/byte bounds
  are required; command/tool overrides refuse before execution. Existing policies
  retain their wire identity when this field is absent. The 52 focused policy,
  current-authority, input and execution tests pass. Eight external-input tests,
  including an additional real offline Cargo build-script read, also pass: the
  captured tree remains current through its passing native test and later source
  edits invalidate the consumer capture without changing provider authority.
  This declares reviewed inputs; it does not infer arbitrary script reads or
  complete system-loader qualification. Durable receipts remain unfinished.

- **External Cargo input custody (locally verified):** Capture explicitly selected
  Cargo-home registry/git trees and merged configuration files outside the project
  before consumer gates. Bind present files and absences, refuse links or later
  replacements, and require metadata package/target paths to belong to captured
  consumer or dependency inputs. Preserve ordinary provisioned registry and Git
  dependencies rather than limiting the bridge to dependency-free consumers.
  This snapshot must compose with local consumer custody and measured tools;
  additional paths selected by configuration/build scripts and positive test
  receipts still need reviewed execution authority before public admission.
  Internal execution now requires typed captured inputs rather than a supplied
  source-identity callback. The 46 focused input/execution/file/CLI tests pass,
  including real Cargo metadata and offline compilation with a vendored registry
  crate and provisioned Git crate. Cargo's hard-linked Git pack groups are accepted
  only when every alias belongs to the captured Git tree; external aliases, source
  edits, configuration drift and uncaptured metadata paths refuse. Full integrated
  release qualification and complete arbitrary gate-input coverage remain pending.

- **Public HTTPS delivery (locally verified):** Connect the existing fixed-origin,
  bounded evidence CAS reader to retained-Cargo check/materialize. Require an
  explicit HTTPS endpoint instead of a local archive, use the binding's exact
  archive digest/size/media type, and pass fetched bytes through the same current
  qualification and package verifier. Credentials come only from an explicitly
  named environment variable. Offline selection must refuse HTTPS before provider
  discovery or transport, with no cache/local fallback. Prove real TLS retrieval,
  read-only checking, exact provisioning, redirects/corruption/missing credentials
  and sanitized diagnostics. This needs no production service or account creation.
  The public CLI, delivery and importer-current suites pass 49 tests, including
  eight CLI tests using a real TLS endpoint or explicit offline refusal. Provider
  authority is supplied by the existing qualification fixture; installed/live
  end-to-end consumer qualification remains required before release completion.

- **Native package layout repair (locally verified):** Both retained Rust products place
  `Cargo.toml` at `source/Cargo.toml`, declare Cargo package `import-proof`, and expose
  library target/import name `import_proof`. Existing preflight incorrectly equates
  the artifact destination with its Cargo package root and Cargo's package name with
  its import name. Match one reviewed library target beneath each artifact destination,
  then check its manifest's exact qualified bytes, Cargo package name/version and
  library name against the reviewed graph before materialization. Refuse ambiguous
  roots, manifests outside the export, changed manifest bytes and workspace-inherited
  package identity. Thirty package-manifest, plan, archive-composition and architecture
  tests pass in 4.829 seconds after correcting a fixture field name; the initial
  failing test log is retained. Archive verification now requires that checker before
  returning any retained product. Real directory-archive fixtures contain nested Cargo
  manifests and Rust source; otherwise valid qualification evidence cannot bypass a
  changed reviewed manifest, package name or version. The expanded 101-test capture,
  lifecycle, importer, manifest and architecture suite passes in 35.269 seconds;
  these authored evidence fixtures do not claim live native compilation. Next,
  compose importer configuration and filesystem custody into transactional consumption.
  Native metadata/gates and transactional consumption remain required.

- **Fresh-checkout provisioning custody (locally verified):** The file reader now
  supports an explicit absent-package phase when checking the retained workspace's
  reviewed after-state. It verifies every authored file and requires each complete
  artifact destination to be absent, binding that phase into snapshot identity.
  Qualified package manifests remain mandatory in archive verification; the separate
  present-package phase verifies their exact on-disk bytes after provisioning.
  Thirty-three file-custody, archive, manifest and architecture tests pass in 8.704
  seconds, including real archive storage with no package directories, authored-lock
  drift and preservation of concurrent additions. Lint, formatting and OpenSpec pass.
  Next, materialize under owned transactional custody and prove native consumer gates.

- **Transactional package publication (in progress):** Prepare a complete package
  tree before publishing it, retaining cooperative write custody and exact before/
  after identities. The publication primitive must atomically refuse existing
  destinations, including empty directories created after preflight. Use native
  exclusive rename on Linux/macOS and Windows' no-replacement rename; unsupported
  filesystems fail rather than falling back to replacement. Preserve conflicting
  directories and changed staging inputs. This is a prerequisite for materializer
  composition, not proof of qualification, transfer or native consumer execution.
  The exclusive publication primitive and architecture checks pass 19 tests in
  3.549 seconds on macOS, including an empty destination created between preflight
  and the native operation. Lint, formatting and OpenSpec pass. Linux/Windows native
  execution and full materializer composition remain unverified.
  Next, compose bounded archive verification with cooperative reservations for every
  destination, complete staging, exact reuse of already-present packages and native
  exclusive publication. Keep authored-file/provider custody through publication;
  rollback only unchanged owned directories and preserve foreign replacements or
  additions. Mixed existing/new destinations must support a second boundary without
  rewriting the first. Return an in-memory custody guard, never a durable admission
  receipt; native metadata/full gates and source-transfer acknowledgement remain
  separate requirements.
  The internal composition now passes 42 focused tests in 9.788 seconds, covering
  real archive verification, fresh and mixed package provisioning, exact reuse,
  current-authority drift after publication, competing reservations, partial
  publication rollback and preservation of foreign additions. Tree custody rejects
  extra directories, hard links and identical-byte replacements; descriptor-based
  permission changes preserve a concurrently replaced file. Lint passes. Evidence:
  `_build/cargo-materialization-final-tests.log`. This remains an internal prerequisite;
  driver and documentation pins are refreshed; lint, formatting and OpenSpec pass,
  and documentation renders 121 diagrams from 539 Markdown files. Eleven architecture
  tests also pass in 3.631 seconds. CLI composition and native consumer qualification
  remain pending. The initial run's two error-type
  assertion failures are preserved in `_build/cargo-materialization-tests.log`.

- **Native manifest full Python gate (verified):** Clean revision
  `d59ec7889c9e3fff2e7aee1eb709c0d33cbf8619` passes 4,896 tests in 5,671.336 seconds
  with 33 skips. Session `84355` exits zero; ledger `20260914T062458Z-4aa939` and
  root stdout/stderr hashes are independently verified. The suite intentionally
  records negative-path child operations; this is the Python-suite/root verdict,
  not a claim that every nested fixture operation succeeded. Evidence:
  `pn-dev/_build/native-manifest-full-terminal-evidence.json` under root `_build`.
  This revision predates the new materialization/current-input/execution adapters;
  those require a fresh full run after their local checks and commit.

- **Cargo cache-marker qualification:** The Linux full suite at `0f5bd4ad`
  stopped after 4,023 tests (72 skipped) when Cargo 1.75 rewrote only the root
  Git `CACHEDIR.TAG` timestamps during offline metadata resolution. The focused
  diagnostic reproduced that exact change. Root Git/registry cache markers now
  retain their pinned bytes and physical identity across timestamp rewrites;
  nested source markers, content changes and replacements still refuse. All 19
  local execution-input and consumer-file tests pass, including the new regression.
  Fresh Linux and full integration qualification remain required.

- **Local consumer file custody (in progress):** The internal reader now captures
  local files with bounded, link-safe reads and retains file and directory physical
  identities. It re-enumerates around execution through `current_identity`, detecting
  additions, removals and replacements. Local Cargo configuration remains captured;
  only declared disposable roots, reviewed Cargo output, Git metadata and reservation
  metadata are excluded. An exclusion hiding a retained manifest, target source or
  workspace-ancestor Cargo configuration is refused. Generated packages remain under
  materializer custody. External Cargo homes/tool inputs, caller composition and
  positive gate receipts still need separate current-authority qualification.
  Installed composition against wheel revision `9809e516` now passes with the
  current provider archive reopened before materialization: two packages, all five
  Cargo targets, and 13 passing tests including eight independent checked-sum cases.
  The real materializer, native graph verifier, measured Cargo/compiler guards,
  local consumer inventory and bounded executor ran together. Saved output hashes
  and every target summary were independently checked; no tests failed, were ignored
  or were filtered out. All five original source files still match their baseline.
  Evidence: `rs-dev/_build/rust-proof/consumer10-terminal-evidence.json` and
  `consumer10-positive-observation.json` under the root `_build` directory.
  This proof uses a reviewed local fixture inventory, an isolated Cargo home and
  explicit absent ancestor-configuration guards. It is not a production importer
  admission or durable acceptance receipt. The preserved setup failures concerned
  compiler authority lookup, fixture identity types and cache-directory layout;
  they stopped before package publication.
  Next, expose the composed path through a public importer flow with independently
  reviewed consumer configuration, bounded artifact transport, complete current
  gate/source authority and durable attributable acceptance. Keep read-only check,
  package materialization, host execution and acknowledged source retirement as
  distinct operations; do not reuse legacy harness receipts as native admission.
  The first public operations now accept explicit reviewed binding/gate identities,
  provider selection and a supplied local archive: `project retained-cargo check`
  reopens current authority and verifies existing package trees without writes;
  `materialize` provisions complete packages under lifecycle/package custody.
  Seven CLI tests pass with real archives and filesystem publication, covering
  exact reuse, missing review, mismatched binding/gates, corrupt archives and
  preservation of foreign files. Provider discovery is a fixture in those tests;
  fresh installed CLI qualification and durable native admission remain pending.
  The combined CLI, importer-file/current-authority, materialization and architecture
  suite passes 54 tests in 20.310 seconds. Lint, formatting and OpenSpec pass;
  driver and documentation authority review pins are refreshed.
  The first test run exposed implicit profiling writes on read-only commands;
  retained-Cargo operations now suppress unrelated update, telemetry and MCP work.
  Current-head Windows CI exposed two portability failures: a native-graph test
  inventory used backslash paths, and directory-entry cached stat records omitted
  physical identity/link-count fields. Replace cached entry metadata with fresh
  no-follow filesystem observations in package and consumer custody, preserving
  hard-link/reparse/replacement refusal; normalize the test inventory to POSIX paths.
  The regression reproduced the cached-stat refusal before the fix. Fresh `lstat`
  observations now pass 49 combined CLI, consumer-file, materialization, actual
  Cargo graph and architecture tests in 19.038 seconds, including hard-link refusal.
  Native Windows rerun remains required. The failed CI job retained 8 failures,
  2,213 passes and 57 skips; this local result does not convert that job to green.
  Separately, the clean full Python run at `ff2ba268` passes 4,950 tests in
  5,755.632 seconds with 33 skips. Ledger `20260914T080755Z-479913`, root output
  byte counts/hashes and clean revision are verified in
  `pn-dev/_build/retained-execution-full-terminal-evidence.json`. That revision
  predates the new CLI and Windows custody fix, which need fresh full qualification.
  The repaired 0.8.4 candidate now passes current-receipt validation (195 tests,
  zero failures or skips, 24 Component locks). Its clean full release check remains
  running; neither the repaired candidate nor earlier resumed gates is release
  attestation.
  Validation: 55 focused consumer-file, executor, materializer, importer-authority
  and manifest-custody tests pass; lint, formatting and OpenSpec checks pass.
- **Measured execution-tool custody (in progress):** The generic local tool binding
  permits a caller-supplied authority identity without an observer guard. Retained
  Cargo execution must reject that weaker form for Cargo, Rust and retained gate
  tools, requiring current measured authority and its guard before any subprocess.
  Preserve the generic binding contract for other callers; enforce the stronger
  requirement at this retained-admission boundary and test each tool position.
  The regression reproduced execution with unguarded asserted identities before the
  fix. The executor now requires measured authority and an observer guard for all
  three positions, while the generic binding remains unchanged. Forty-eight combined
  tests pass in 22.031 seconds, plus an observer-drift test in 0.612 seconds that
  preserves the completed observation and prevents subsequent execution. Lint,
  formatting and OpenSpec pass; documentation renders 121 diagrams from 539 Markdown
  files. Pins are refreshed and 33 peer branches preserved. Proofs:
  `_build/cargo-tool-custody-reproduction.log`, `_build/cargo-tool-custody-tests.log`
  and `_build/cargo-tool-observer-drift-test.log`. The running full suite at
  `ff2ba268` predates this additional fix.

- **0.8.4 live sample recovery:** Session `97330` now passes loan-risk and playback
  after the public-interface backport, along with seven other newly reported sample
  passes. Self-hosting fails closed because OpenCode exits zero with only an intent
  statement and no source files. Preserve `_build/084-sample-contract-live.log` and
  its terminal record in `08-dev`. One same-revision retry is active as session
  `74322`, log `_build/084-sample-contract-retry-live.log`; no source changes were
  selected for that retry. Diagnostic checkpoint completion still requires a later
  fresh release run from gate one.

- **Retained native execution (in progress):** Hold materialized-package reservations
  while running bounded native processes. Recheck importer, package, consumer-input
  and measured-tool custody before/after each phase. Verify locked Cargo metadata
  against the reviewed graph before any retained gate and again after the full
  ordered gate list. Require explicit host-execution authorization and offline gate
  compatibility; preserve failed command observations without claiming acceptance.
  Positive test receipts, consumer source-lock resolution and source transfer remain
  separate required authority checks.
  The consolidated `24c57372` full suite exposed one integration
  regression after 4,167 tests: reservation acquisition no longer masks body
  `OSError`, while retained package publication still depended on that old behavior.
  Translate publication races at the retained materialization boundary after its
  rollback path runs. The focused materialization, reservation and lifecycle batch
  passes 50 tests in 54.178 seconds; full candidate qualification remains required.
  The internal bounded runner now passes 47 execution/current-input/materialization
  and architecture tests in 19.734 seconds. Tests use process/graph doubles at the
  execution seam and cover ordering, authorization, graph refusal before build,
  nonzero gate observations, consumer/package drift, duplicate metadata, compiler/
  output overrides, links and offline network-gate refusal. The real native probe
  remains separate evidence; this adapter still needs full installed integration.
  Lint, formatting and OpenSpec pass, and documentation renders 121 diagrams from
  539 Markdown files. Pins are refreshed and peer branches preserved. Initial
  override/path assertion failures are retained in `_build/cargo-execution-tests.log`;
  final results are in `_build/cargo-execution-final-tests.log`.

- **Current importer authority composition (in progress):** Read the importer
  project and an explicitly reviewed repository build-plan file under bounded file
  custody. Preserve every declared command; never infer full retained gates or
  importing trust from the candidate archive/binding. Binding approval and logical
  store selection are explicit caller configuration. Compose these inputs with
  independently reopened provider promotion, current recipes/oracle/command/profile/
  driver authority and the measured Cargo/Rust compiler identities. Refuse non-Cargo
  providers, missing tool bindings and any later input drift. This read-only adapter
  neither executes gates nor certifies source ownership/transfer.
  The reader and composition are implemented internally. Thirty-seven importer,
  archive/materialization and architecture tests pass in 11.205 seconds, including
  actual reviewed gate-file custody, duplicate/unknown JSON refusal, path/link/size
  checks, full command preservation, native drift and fixture archive reopening
  through the composed current inputs. Native provider objects in these composition
  unit tests are fixture doubles; installed end-to-end importer admission remains
  pending. Lint, formatting and OpenSpec pass; documentation renders 121 diagrams
  from 539 Markdown files. Driver/documentation pins are refreshed. Peer survey
  preserves 33 collectable branches, with no collectable worktrees or green review.
  The initial six fixture-construction errors (missing required expected output) are
  preserved in `_build/cargo-current-tests.log`; final results are in
  `_build/cargo-current-composed-tests.log`.

- **Native consumer probe (in progress):** Reopen the installed-qualified `live9`
  archive through current provider/native authority, copy its exact sole package
  export to an explicit probe input, and stage it using the bounded directory decoder
  and package-tree custody adapter. A disposable ordinary Cargo workspace will depend
  on that package by path and run independent checked-sum cases with locked, offline,
  all-target build/test commands. Keep Cargo output separate and recheck package bytes.
  This probe does not replace reviewed importer gate/store configuration, full
  binding admission, monorepo source ownership or acknowledged transfer. Those remain
  required for the final retained-Cargo bridge.
  The real native probe now passes: two workspace packages resolve by the intended
  path, locked/offline workspace build and all-target tests succeed, and all eight
  independent consumer cases pass. Exact package bytes/physical custody and the
  generated workspace lock remain unchanged. This used an empty initial Cargo home
  and no model invocation. Command output hashes and the original five-file source
  baseline are independently rechecked. Evidence: `rc-dev/_build/consumer9/proof.json`,
  with current-authority export input under `rs-dev/_build/rust-proof/consumer9-input`.
  This exercises the real package-tree staging and custody helpers, not yet the
  complete reviewed importer materialization entry point. Keep that distinction in
  final bridge qualification.

- **Installed Rust qualification (verified):** `project8` completes two clean
  all-target Cargo qualification runs using the verified `7228d26e` wheel. Both
  retained runs reopen through the installed provider/native/current-command
  verifiers without diagnostic patches. Qualification identity:
  `sha256:b47c2062317459b1d4e3d23d0a55ad696fcbbea9b0da337c67e35e94f0eb71c1`.
  The 1,578,753-byte archive is
  `sha256:eff31a32e25d5e2ec88da577a93168f15eaca6c63fbc613d683597394e4e46c8`.
  Hash, ZIP integrity, exact five-file baseline inventory and both current-authority
  reopens pass. Evidence: `rs-dev/_build/rust-proof/live9-terminal-inspection.json`
  beneath root `_build`. This establishes provider qualification, not retained Cargo
  consumer admission or source retirement. Next, compose current import authority,
  verified package provisioning and full native consumer gates for the reviewed
  prospective retained workspace.

- **0.8.4 patch-content decision — structured sample contracts:** Backport
  already-landed correctness commit `9699053a4a419a2e6437467598ac79dce1cf738e`.
  It binds the existing loan-risk and playback application contracts as public
  interfaces, preserving the DMN/SCXML behavior and independent oracle. The current
  1.1 branch already includes the repair. The 0.8.4 live failure reproduces the
  missing authority on the patch line. The backport CLI requires `release/0.8.x` and its isolated worktree; temporary
  branch-name and checked-out-branch refusals changed no content. Documentation
  conflicts were resolved deliberately on that line, preserving its older scope.
  Backport `43b0829e` passes the original prompt-projection regression, fast checks
  and 131-diagram documentation gate. Fresh live release checks remain pending.
  This is bounded correctness work, with no schema/Flavor or protocol change.

- **Fresh Rust qualification and 0.8.4 live gate:** The verified library-command
  wheel has accepted the unchanged signed review and baseline into `project8`.
  Current lock/interface/import-surface checks preserve the eight-case oracle and
  exact profile. Two clean all-target Cargo qualification runs are active in
  `rs-dev`, session `85528`, with plan `_build/rust-proof/live9-plan.json`.
  The baseline remains retained and source retirement remains unacknowledged.
  Separately, 0.8.4 session `98114` exited 2: installed-project live execution
  passed, then `loan-risk-gate/python` packaged acceptance raised `KeyError: Age`.
  Its application contract and oracle require lowercase `age` and `income`, while
  DMN inputs use `Age` and `Income`. The retained context selects the 2,401-byte
  DMN specification; application-contract delivery through the generation envelope
  still needs tracing before a repair is chosen. Preserve the failed output and
  twelve reusable diagnostic gates. Details:
  `08-dev/_build/084-loan-risk-acceptance-failure.json` beneath root `_build`.

- **Library command repair wheel (verified):** Installed-wheel qualification at
  `7228d26e5d1bbe61d7aff99f0824e6ab934652f8` passes all three ledger nodes in
  `20260914T070347Z-601d3b`. Independent output hashes, clean source revision and
  release-file validation confirm manifest
  `sha256:3283a354ae958ea7a1344a3ea3a5d357c431552475577eb07a184216d4b9eb7f`
  and wheel
  `sha256:09b222f2b3d380c18d94acc36d6aec35eadaf84749b28025578815f322f3cb75`.
  The exact wheel is installed in the managed Rust runtime; the observed 849-member
  distribution is
  `sha256:0e9f33d874edd3a564b43a4a888caa099ad4bea1ed8a93d0bf9c0855c6fb0f65`.
  Proofs are `mw-dev/_build/library-command-wheel-terminal-evidence.json` and
  `rs-dev/_build/rust-proof/runtime-library-command-observation.json` beneath the
  root `_build`. Fresh promotion and installed-runtime Rust qualification remain
  pending; the previous archive and diagnostic-only replay remain unchanged.

- **Capture-repair wheel (verified):** The combined installed-wheel gate at
  `acebd829bd34064520114ab2d71d299097273068` passes after the preserved disk-full
  failure. Its retained manifest identity is
  `sha256:9a3f0846e77d22cc942d406495f20d3a3698a677b647c2b414e1145ca5ea06c9`,
  with wheel identity
  `sha256:f0bf6dff71d8468978efe9ab4906268d53d607f94c4fb10297a247be5b347ed1`.
  Ledger terminal state, output hashes, manifest and installed distribution were
  independently checked. Two fresh authorized Rust qualification runs are now in
  progress with that noneditable wheel, unchanged reviewed boundary and eight-case
  oracle. Full archive reopening and retained consumer execution are still required.

- **Library command-authority reopening (in progress):** The next real Rust
  qualification completes two clean runs and emits archive
  `sha256:63c6d4a6957c69f709be6d8dcd49e5c30c50748a530f1bcc4f801d128823192d`.
  Its current-authority reopening reaches the command verifier, which incorrectly
  asks a typed library for executable entrypoint contracts. Preserve the archive;
  verify the library's actual top-level command records without inventing an
  executable entrypoint. Upgrade library fixtures to carry real typed import
  surfaces so this failure is covered; keep executable entrypoint checks unchanged.
  The upgraded fixture reproduces the same entrypoint refusal before the fix.
  With the fix, 106 capture/lifecycle/importer/file-custody/architecture tests pass
  in 31.788 seconds, plus the executable-command build/test/cache regression.
  Missing library command records still fail; lint, formatting and OpenSpec pass.
  Diagnostic replay reopens both runs from the unchanged live archive with only
  the repaired verifier function substituted in memory. Current provider/native
  expectations are independently resolved; no archive bytes or installed files
  are changed. This diagnoses complete record retention, not qualification or
  consumption authority. A wheel containing the fix and its qualification remain
  required before the native consumer proof.

- **Native Cargo process capture (locally verified):** Offline diagnostic replay of the
  preserved Rust archive, supplying only the two deterministic missing index records
  in memory, reaches another missing record: Cargo's build-process observation.
  The archive was not rewritten or qualified by this diagnostic. Cargo currently
  hashes its process/target records without retaining them; product reopening also
  handles local/NPM builds but lacks Cargo's native format. Retain unchanged Cargo
  process identities and exact output, target, lock and metadata bytes, then verify
  all three successful phases, plan/tool/target bindings and the dependency-evidence
  closure before accepting the sealed artifact. The actual Cargo adapter with a
  controlled subprocess fixture now reopens both executable and library artifacts
  after workspace removal, and refuses missing records, foreign compilers/plans,
  unsuccessful or malformed phases and unbound evidence files. All 59 focused
  Cargo, capture and architecture tests pass in 29.256 seconds, together with lint,
  formatting, OpenSpec and documentation checks (121 diagrams from 539 Markdown
  files). Installed/live verification remains required; this does not grant importer
  trust or retire source.

- **Generated-index capture repair (locally verified):** The two-run Rust proof qualified
  under installed revision `e452fa94`, with eight baseline parity cases per run.
  Archive digest `243bbc26432252fc0bb2327566872b31312594e18531a7bc11231a3c9ca223ff`
  and baseline bytes verify, and current provider/native authority reopens. Full
  product reopening nevertheless refuses a missing disabled-source-index record.
  The filesystem rebuild uses `DisabledGenerationIndexer`, while capture attached
  only to lifecycle ports and the importer expected the alternate local-tree index.
  Retain the actual selected indexer's unchanged identity document at execution,
  validate both closed index formats against the current run, and cover the real
  disabled-index capture/reopen path plus missing, substituted and extra-field
  refusals. All 53 focused capture/filesystem qualification tests pass; the final
  focused rerun also passes, together with lint, formatting, OpenSpec and documentation
  checks (121 diagrams from 539 Markdown files). The original archive remains
  incomplete and preserved; new installed/live qualification is required.

- **Installed catalog repair qualified:** Wheel qualification at `26a326c9`
  failed in run `20260914T021608Z-c83897`: the installed catalog could not resolve
  the retained-library export-set reference. The failed wheel and runtime remain
  preserved. Absolute catalog fragments at `167376d7` pass all 45 focused tests
  and installed qualification `20260914T022904Z-a3b470`; actual wheel and terminal
  log hashes were verified. Rust qualification used that installed wheel and then
  exposed the separate library build-intent capture defect recorded above.

- **Public evidence retention (local implementation; qualification pending):** Add an explicit local evidence-store
  selector to Standard library qualification. Capture and publish the bounded
  archive through the existing immutable CAS, verify stored bytes before scratch
  cleanup, and return its exact reference only after normal current-authority and
  promotion admission. Reject stores inside scratch or the retained baseline. This is transport persistence,
  not reviewed importer trust, consumer admission or source retirement.
  Sixty-nine targeted tests pass, including real local CAS publication/readback
  through the public CLI with injected lifecycle results, failure before admission,
  authority drift after publication, and scratch/baseline overlap refusals. These
  fixtures do not constitute live model-backed qualification or retained-consumer
  admission. Full and installed qualification of this added command path remain
  pending.

- **Release target:** 1.1.0
- **GitHub issue:** [#380](https://github.com/NVIDIA-dev/literate-ai/issues/380)
- **Priority:** P1
- **Owner:** Retained-source boundary transfer and artifact consumption
- **Direction:** Resolve issue #380: replace a retained Cargo crate with a qualified native library without committing generated source or relying on ambient cache.
- **Conclusion:** Record the required reproducible bridge in 1.1. Review an identity-bearing checked-in binding and authenticated exact-artifact retrieval design before implementation; existing native graph consumer bindings alone do not prove retained Cargo workspace consumption.
- **Integration repair locally qualified:** PR #397's Windows shard exposed differing
      pathname/descriptor `ctime` meanings in CPython 3.12.10. Delivery must compare
      creation timestamps across APIs and preserve each API's full before/after
      metadata checks. Deterministic timestamp and mutation regressions accompany
      the repair. Exact `dd99a34a` passes all 4,741 local Python tests in 5,724.470
      seconds with 30 platform skips (run `20260913T181506Z-4f8a12`); its terminal
      root step, retained stdout/stderr hashes, clean revision and removed
      checkpoint were verified. Its installed-wheel run `20260913T182442Z-e6245c`
      also passes, including lock-health HTML: the 2,652,554-byte wheel has SHA-256
      `2bb51234f2604fb685dd9eaa8ae1adb3b7b42afdbfb94e292695dd4399885ddb`.
      All 15 hosted jobs passed on repaired integration head `5e17f30a` in
      [CI run 34779317980](https://github.com/NVIDIA-dev/literate-ai/actions/runs/34779317980).
      PR #397 merged it as `8448d80a`; this qualifies that integration scope,
      while the later retained-import implementation remains under qualification.
      The separate Windows wheel retry (`34770004200`, attempt 2, job
      `103772160996`) passed at pre-fix `87abbb0c`; it does not qualify this repair
      or establish the original lock-health render timeout's cause.
- **Design review:** [ADR 0040](../../decisions/0040-retained-cargo-library-bridge.md)
      was explicitly accepted by the maintainer on 2026-09-12, together with
      ADR 0041. It covers model-free exact-artifact delivery, ordinary Cargo
      dependency/membership changes, current qualification custody and
      acknowledged boundary transfer.
- **Next action (in progress):** Complete the concrete filesystem resolver and
      custody for current provider promotion/lifecycle, tool and retained-gate inputs,
      then transactional materialization using the composed archive verifier.
      Durable local bundle publication and typed Cargo plan reopening are implemented. Importer trust,
      transactional materialization, native Cargo graph integration and acknowledged
      boundary transfer remain required by ADR 0040.
- **Importer authority integration finding:** Current `ProjectDefinition` has no
      named artifact-store configuration. Existing retained harness authority uses
      inventory stages with shell command text, evidence paths and working directories;
      Cargo workspace plans use typed argv/environment commands. Complete the reviewed
      importer configuration and explicit command projection under custody before
      connecting the current archive verifier to consumption. Do not obtain current
      store approval or full gate expectations from the candidate binding/plan itself.
      Keep store credentials local and preserve full retained stage coverage, including
      root-stage coverage rules. Tests must reject changed store/review files, dropped
      stages, altered argv/environment and mid-read drift before artifact retrieval.
- **Native provider input composition (local implementation):** Resolve complete
      Standard commands from the current locked Flavor/tool closure and load the
      independent library oracle through bounded file custody. Bind its cases,
      specification, public interfaces and import surface to current provider
      authority; recheck tools, oracle/harness and provider files before reuse.
      All 48 focused provider, oracle, qualification, importer and architecture
      regressions pass in 36.566 seconds. Real lock, promotion and oracle files
      compose with measured installed fixtures and injected native tool observations;
      the tests reject changed files/tools, mismatched current authority, oversized
      harnesses and mutations during capture without invoking a generated runtime.
      These fixtures are not live qualification. Full and installed qualification,
      importer gate/store admission and transactional consumption remain required.
- **Importer binding structure:** The current v2 contract pins importer project,
      configured store name, exact exports, archive, qualification/run identities,
      verifier/policy and workspace plan. Every graph export, including non-library
      dependencies, must have one portable nonoverlapping destination in identity
      order. Parsing grants no consumption authority. All 43 focused contract/schema
      and architecture tests pass in 3.249 seconds, covering round trips,
      missing/foreign exports, overlapping paths and rejected trust flags. Lint and
      formatting pass; full qualification of this new binding remains pending.
- **Concrete Cargo workspace plan:** The binding's workspace reference now has a
      typed current-v2 record for manifest/lock preconditions and changes, the full
      native graph, tool identities, target/features and existing gate commands.
      The existing Cargo graph verifier consumes that same round-tripped graph.
      Bounded canonical plan reopening checks the pinned bytes, library names and
      destinations, and refuses output overlap with bound exports. These checks
      grant no execution or importer authority: current provider/maintainer
      admission, actual tool measurement, manifest custody, full gate comparison
      and transactional consumption remain the next required composition.
      All 54 focused plan, binding, schema, architecture and native Cargo graph
      tests pass in 3.445 seconds. The plan-derived locked/offline metadata command
      matches real Cargo's graph without changing its file inventory; this fixture
      observes metadata and does not execute the recorded consumer build/test gates.
      Lint and formatting pass. Full and installed qualification of the added plan
      remain pending.
- **Current input preflight:** A read-only promotion path now shares the existing
      lock and lifecycle evidence checks without appending a qualification event.
      Cargo preflight requires independently reviewed importer/binding/store
      authority, the current qualified provider and selected run, current tool
      identities and exact retained gate commands. All 51 focused promotion,
      materialization, plan and architecture tests pass in 4.264 seconds, including
      persisted promotion reopening, changed-current-authority refusals and
      rehashed qualification runs naming a foreign Component lock. This
      returns only a plan; complete archive verification, independently resolved
      filesystem inputs and before/after custody still need composition before
      package consumption. Full qualification remains pending.
- **Archive composition:** The read-only importer operation now performs preflight,
      exact bounded named-store/archive reads and complete product reopening, then
      checks custody and independently resolves current inputs again before returning
      bytes. Invalid review and oversized references refuse before transport;
      substituted or incomplete archives and mid-read input drift prevent return.
      Authored contract fixtures compose the real preflight, promotion checks and
      archive/product verifier. They do not provide a production filesystem resolver,
      perform consumer execution or constitute live model-backed qualification.
      All 126 capture, lifecycle, promotion, plan and architecture regression tests
      pass in 33.041 seconds; lint and formatting pass. Shared fixtures now support
      exact current target/specification and promotion-audit bindings for this
      composition while retaining their previous defaults. Full and installed
      qualification of the composed importer remains pending.
- **Importer file custody:** A bounded reader now pins actual project, reviewed
      binding, plan and manifest/lock bytes and checks the selected before/after
      state's required absences. Revalidation refuses changed files, unsafe links
      and concurrent occupation of a planned addition without deleting foreign
      files. All 48 focused filesystem, archive, plan, project-configuration and
      architecture tests pass in 7.102 seconds. A real local evidence-store fixture
      composes archive verification with this filesystem guard; changing Cargo.lock
      during retrieval prevents product return. Provider authority remains authored
      fixture data in that test; its concrete filesystem resolver, native tool/gate
      observations and transactional consumption remain required.
- **Current provider recipe reader:** A read-only filesystem composition now opens
      the provider's exact lock/catalog and projects every node's current recipe
      through Standard's model-binding logic. The importing authority explicitly
      selects the logical provider/model; no coding executable is selected and no
      generation workspace, cache or CAS is created. All 35 focused reader,
      node-preparation, locked CLI, archive and architecture regression tests pass
      in 8.749 seconds. The two-node filesystem fixture works with empty PATH and
      process launches prohibited, preserves every input byte, and refuses changed
      dependency, workflow and routing inputs, including drift during projection.
      Current model changes alter both node recipes. Promotion/lifecycle and native
      tool/gate resolution still need composition before importer consumption;
      full and installed qualification of the new reader remain pending.
- **Current qualification verifier reader:** Current profile files now reopen with
      bounded regular-file custody and duplicate-field refusal. Verifier and case-map
      derivation is shared by qualification execution, evidence recording and archive
      reopening, preserving the existing record shape. No original baseline source
      tree or process execution is needed to compute current expectations. All 73
      profile-reader, filesystem-qualification, capture, importer and architecture
      regressions pass in 26.154 seconds. Changed cases/source identities change the
      expected verifier, and changed profile bytes invalidate custody. Current promotion,
      profile-selection authority, installed policy and native tools/gates still need
      composition. Full and installed qualification of this reader remain pending.
- **Current persisted promotion reader:** The provider head, promotion audits and
      exact qualification result now reopen through the filesystem authority stores
      and shared qualified-lock verifier. Current head is checked after reading;
      revalidation repeats evidence reopening and refuses invalidation, changed
      audit inputs, substituted records and head drift. All 66 promotion,
      materialization, current-recipe/profile, importer and architecture regressions
      pass in 9.135 seconds. The real persisted fixture preserves all bytes and four
      authority events on success; an intervening invalidation remains intact when
      admission refuses. Current lock/closure/verifier/policy expectations in this
      fixture are authored inputs, not a complete production resolver. Their
      independent derivation and guards, installed authority, native tools/gates and
      transactional consumption remain to be composed. Full qualification is pending.
- **Current generation closure derivation:** The provider generation snapshot now
      derives the closure from current locked workflow/routing references and the
      actual promotion audit, with a nonempty audited subset for every selected
      Flavor plus forward skills. It rechecks audit bytes and generation custody
      before return, without reading a historical closure or running a process.
      All 63 current-reader, promotion, materialization, importer and architecture
      regressions pass in 9.180 seconds. The filesystem fixture derives a closure
      when no historical closure exists, rejects a missing selected Flavor despite
      another audited Flavor and refuses changed audited inputs. Current qualification
      identity, profile, installed policy and native tools still need to join this
      derivation in the complete provider resolver; full qualification remains pending.
- **Composed current provider authority:** Project configuration, locked generation,
      current parity profile, persisted qualification and measured installed Standard
      binding now join in one guarded read. All run driver/distribution identities
      must match current installed authority. Revalidation checks installed payload
      again after promotion reopening. All 51 provider, profile, binding, importer
      and architecture regressions pass in 16.845 seconds; lint, formatting and
      OpenSpec checks pass. The fixture uses actual project/lock/profile/promotion
      files and the real installed observer over fixture distribution files, with
      authored qualification runs. It refuses project drift, installed payload drift
      and a payload replacement during promotion revalidation without modifying
      foreign bytes. This is not live provider qualification. Native tool/command
      and oracle resolution, importer/gate composition and transactional consumer
      execution remain the next required work; full/installed qualification is open.
- **Main integration:** PR #397 merged as `8448d80a` after all 15 jobs passed
      on `5e17f30a`; #394 and #395 are merged through that ancestry. Retained-import
      development now incorporates that base while preserving its local capture,
      archive and promotion repairs. Both changelog histories are preserved, with
      no overlapping source edits. All 258 focused compatibility tests pass in
      134.473 seconds with two skips; fast checks and combined authority review
      pass. Full-suite, installed-wheel and hosted qualification of the combined
      retained-import branch remain required.
- **Combined draft qualification:** Installed-wheel checks pass at exact
      `c19d34d0`, including installed HTML and lock-health verification. The
      2,675,769-byte wheel has SHA-256
      `164e1139cca13c0ab8f81547dfb56adb287c36ff155981270b2f3c2103cc280e`;
      retained manifest identity is
      `sha256:684e397896f3ba00564aad975a3e46567346417eaa641d8b7c9131cf4dbfc97a`.
      Run `20260913T215248Z-c9562f` ended successfully; wheel bytes, terminal
      stdout/stderr hashes and the exact clean source revision were verified.
      The independent full `make python-check` run at that same revision passed
      all 4,806 tests in 5,917.567 seconds, with 30 platform skips. Run
      `20260913T215303Z-f80e66` and its root step are terminal successful; retained
      stdout/stderr bytes and hashes and the clean revision were checked. These
      checks cover the combined draft, not completion of
      provider admission, source retirement or the broader 1.1 release.
- **Retained/observability integration full suite:** Exact clean `495ab34b` passes
      all 4,811 tests in 6,231.392 seconds, with 30 skips. Run
      `20260913T224642Z-0e78ca` closed successfully at
      `2026-09-14T00:30:38.958Z`; its root step, retained test verdict and output
      bytes were checked. The 4,188-byte stdout has SHA-256
      `99c0008a0c834add55b942f6a7dfee0bdbf2581cc45351ef7c0acca9f875af7f`;
      the 8,448-byte stderr has SHA-256
      `d9c9e1e572beef778a5b66f97e292644dc215146e3f2258afbc5492adf674765`.
      This verifies retained-product reopening, verification-health rendering and
      timeout diagnostics together. It predates the publication, wrapping, Git
      metadata and importer follow-ups; those changes require their own full
      qualification. Hosted Windows failures and the broader release remain open.
- **Publication integration wheel:** Exact `26ab0f1d` passes installed-wheel
      qualification in run `20260913T231537Z-7473db`. The retained 2,679,202-byte
      wheel has SHA-256
      `51a4b6134cd97fc861937fdac69e84c6da031ad7ab0d422e713ffb668c004638`.
      Source revision, clean status, artifact bytes, successful inner result and
      terminal ledger output hashes were verified. This includes local evidence
      publication, verification-health rendering, narrow-screen wrapping and fresh
      Git metadata batching. Its exact retained verification-health HTML artifacts
      also pass eight browser cases: 1280/390-pixel viewports, JavaScript on/off,
      current/failed locks, and all check/provenance panels opened and closed.
      Screenshots and accessibility trees were retained; mobile and desktop visual
      inspection confirms readable diagnostics and provenance, with no overflow,
      runtime errors or external requests. Artifact bytes match the installed
      run's records. Full `make python-check` at that same clean revision also passes:
      4,818 tests in 5,607.722 seconds with 30 skips. Run
      `20260913T232043Z-33b26a` closed successfully at
      `2026-09-14T00:54:23.012Z`; terminal verdict and retained output bytes were
      verified. The 4,188-byte stdout has SHA-256
      `9ac9aa894224e835c806c10f602e49b67a083ed5740a8a0cfa2050384ab28b3d`;
      the 8,455-byte stderr has SHA-256
      `502b6b3b179ee8eab19fa08bab9ca7e91e017760946a8bf03cb6bab4342c7cdd`.
      Hosted qualification remains required; importer work is subsequent to this
      tested revision.
- **Publication hosted qualification:** The `26ab0f1d` matrix
      `34794386006` completed with 14 passes and a Windows installed-wheel HTML
      timeout. Repair `25b8d8df` removes a discarded preliminary source read while
      preserving current-source publication checks and the existing deadline.
      Its installed-wheel run `20260914T014307Z-9e524c` passes; the 2,679,202-byte
      wheel SHA-256 is
      `81e00519c0a443e07afc94e0c158fdb081551195712f088ae4bee95dc03f7fc2`.
      Full Python run `20260914T014335Z-9238a5` passes 4,818 tests in 5,457.319
      seconds with 33 skips. Clean revision, terminal verdict, actual wheel and
      retained root output hashes were verified. The subsequent bounded HTML
      deadline repair at `73dd5809` passes all 15 checks in completed CI run
      `34806944053`; PR #398 merged as
      `d273686f16981915d1ffe240f5b1d619794f7561`. Current importer development
      remains on its own branch and requires its own qualification.
- **Concurrent CI repair:** PR #399 (`d1bdf135`) independently raises the installed
      HTML timeout from 120 to 300 seconds and repository Git timeout from 10 to
      30 seconds, with corresponding unit assertions. It overlaps two files in
      #398 and remains preserved on its own branch. Its terminal matrix passes
      the Windows wheel but fails Ubuntu/Python 3.14 and Windows test shard 3;
      four other Python jobs are cancelled. Failed-job logs in run `34794931052`
      show configured lifecycle driver `28973c4a` differing from computed
      `4c9e5c7f`; the runner identity matches. The source changes need reviewed
      driver repinning and fresh qualification before consideration. It is not
      green, and the diff alone does not establish the cause of the Windows delays.
- **Persisted promotion identity repair:** The promotion verifier now compares
      typed lifecycle-result identities directly. A persisted-file regression
      reproduced the prior rejection of matching qualification and now reopens it;
      the same result stored under a foreign identity still refuses. All 48 focused
      locked-promotion, materialization, service, journal and lifecycle-runner tests
      pass in 1.102 seconds without skips. Full qualification remains required.
- **Persisted archive reopening:** Both retained runs pass the composed verifier
      after the complete archive is stored in the existing immutable filesystem
      evidence store, the writer and encoded archive are discarded, and a fresh
      read-only store supplies the verification bytes. The transport directory is
      removed before product verification. All 59 capture, archive and evidence-store
      tests pass in 22.836 seconds without skips. This proves storage composition;
      it does not implement the publication/admission command.
- **Producer archive completeness:** Exact captured package bytes now join the
      producer’s bounded immutable evidence output under their content identities.
      An adapter-output archive round trip after scratch-reference cleanup reopens
      every captured package. All 68 focused archive, capture, filesystem adapter
      and lifecycle-runner tests pass in 21.862 seconds without skips, including
      aggregate read bounds and all-or-nothing failures. Durable publication and
      importer admission remain separate, unfinished work.
- **Evidence transport:** The internal adapter encodes captured immutable records
      and package bytes in the existing canonical directory archive and reopens
      them under an explicit pinned blob reference and byte/record bounds. Both
      clean-run products reopen through the composed verifier after an archive
      round trip. Rehashed archives with foreign paths, modes or substituted record
      bytes refuse. All 62 archive, capture, directory-reader and architecture tests
      pass in 23.759 seconds without skips. This transport does not grant importer
      trust or publish files; durable publication and explicit admission remain open.
- **Capture completion custody:** The producer revalidates current provider,
      Standard binding and independent oracle after all package reads, before
      exposing either retained packages or evidence. Authority changing during
      the final read refuses with empty public capture state and cleared scratch
      references. All 64 focused capture, filesystem adapter and lifecycle-runner
      tests pass in 22.780 seconds without skips. This internal capture check does
      not complete durable publication or importer admission.
- **Retained dependency evidence:** Every product-reopening run requires the
      current Component's locked managed-graph record and revalidates raw source
      and resolved CycloneDX documents, including their exact lifecycle transition.
      Recomputed bindings must equal the build evidence. Authored command fixtures
      reopen after cleanup and reject missing records, misstated counts and
      rehashed foreign Component identities. Two-run contract fixtures retain
      distinct valid BOMs; a missing second-run source or resolved BOM blocks all
      package bytes. The combined suite runs 206 tests successfully in 14.296
      seconds, with two skips. Source/artifact file-tree custody remains required.
- **Current recipes during product reopening:** Callers must supply every and
      only current locked Component recipe. Every clean run validates its suite
      bytes and complete case membership against those recipes; source candidate
      and provenance recipe identities must also match. Two-run contract fixtures
      now retain full, distinct generated suites. Missing/extra/changed recipes,
      a missing second-run suite and a current suite paired with foreign source
      recipe evidence all refuse before package bytes. This closes recipe
      composition; complete portable importer admission remains open. The combined
      suite runs 188 tests successfully in 13.103 seconds, with two skips.
- **Current generated-suite authority:** Producer capture reprojects recipes
      through the configured runtime adapter against guarded current locked
      authority and validates retained suite bytes with the existing recipe,
      specification-reference, invocation and result-shape checks. Every retained
      case definition and each entrypoint's membership must match that suite.
      Single and multiple-entrypoint authored fixtures reopen after cleanup;
      missing suites, changed recipes/locks, rehashed foreign references and
      omitted cases refuse. A producer-boundary test proves that refusal prevents
      product-context retention. The combined suite runs 186 tests successfully
      in 12.285 seconds with two skips.
- **Generated-test process evidence:** Every reopened run requires retained case
      definitions, attributed observations and exact successful process outputs.
      Single and multiple-entrypoint fixtures reopen after temporary custody
      removal; missing records, rehashed foreign phases/plans/entrypoints, failed
      or duplicate output cases, duplicate JSON keys, non-text outputs and added
      fields refuse. A missing second-run generated-test observation blocks all
      package-byte reads. Full source custody still requires verification. The
      combined capture/lifecycle/
      npm/CLI/native-oracle/architecture suite runs 175 tests successfully in
      13.367 seconds, with two skips.
- **Build process evidence:** Run reopening checks exact command or npm build
      records before package bytes. npm reopening reparses bounded retained
      manifest/lock bytes with the existing authority parser and checks inventory,
      dependency membership, install/inventory commands and syntax observations.
      Filesystem package-root discovery remains separate. Missing records and
      rehashed foreign bindings, boolean/nonzero statuses or extra fields refuse.
      The combined suite runs 163 tests successfully in 12.533 seconds with two
      skips. This does not prove complete tree custody or authorization closure.
- **Execution process evidence:** Run reopening checks single and multiple
      entrypoint execution observations, exact plan/phase/exit/output bindings,
      each retained unit and aggregate runtime/output records. The real local
      command fixtures reopen after temporary custody removal. Missing records,
      rehashed phase/plan/output drift, boolean/nonzero exit statuses, added
      fields and non-text output refuse. All 161 combined lifecycle/capture/npm/
      native-oracle/CLI/architecture tests pass in 11.415 seconds, with two skips;
      an additional regression proves a missing second-run execution record
      prevents first-run package reads. These checks do not complete build/test/
      root-package/parity evidence closure or durable publication.
- **npm record retention:** The producer now retains existing npm install/
      inventory observations, the npm build envelope, target/source authority
      payloads and exact package manifest, lockfile, inventory and dependency
      evidence bytes. The lifecycle fixture reopens all of them after temporary
      source/artifact removal; npm and Node execution are injected fixture
      boundaries. Existing target/source identity payloads are AST-identical.
      All 154 combined npm, command-adapter, capture, lifecycle, native oracle
      and architecture regressions pass in 12.495 seconds, with two skips.
      Required-record validation and durable bundle publication remain open.
- **Composed library oracle evidence:** Product reopening now requires the
      caller-reopened current Component lock and library oracle. It checks every
      clean run's exact root-package acceptance, retained harness, cases and
      results before package bytes. A substituted observation in the second run
      blocks retrieval of the first run's product. Missing oracle/harness/case/
      result/root-acceptance records and current oracle interface drift refuse.
      All 101 capture, lifecycle, native JavaScript oracle, filesystem, CLI and
      architecture regressions pass in 7.504 seconds. The two-run contract fixture
      does not compile source or prove native regeneration.
- **Current provider admission evidence:** Capture checks current prepared
      authority, installed Standard distribution/policy and the reloaded acceptance
      oracle after all clean runs. Final admission repeats those checks and reopens
      promotion evidence before any qualification record or authority append.
      Mid-run harness, unchanged-case oracle authority, installed distribution and
      promotion-record drift refuse. Capture failure exposes no partial records
      and performs no package reads. All 149 focused CLI, capture, lifecycle,
      promotion, binding and architecture regressions pass in 10.116 seconds. These injected
      boundary tests do not prove live generation or durable bundle publication.
- **Current Standard binding:** Product reopening now requires the caller's
      typed current Standard driver and compares every run's driver, policy and
      framework-distribution identities with it. Consistent historical records
      cannot substitute for that current binding. Typed fixtures now use a real
      driver identity in their receipts; missing bindings and changed policies or
      distributions refuse before package bytes. All 136 focused capture,
      lifecycle, CLI, binding and architecture tests pass in 27.644 seconds,
      without skips. Independent binding resolution/guards remain caller-owned;
      full qualification and importer admission remain open.
- **Baseline inventory retention:** The parity producer now retains its existing
      checked `SourceInventory` under the pinned baseline identity, using the
      shared evidence limit. Offline parity requires that record and restores it
      through the existing inventory parser. The authored subprocess fixture
      reopens its inventory after baseline deletion, and missing inventory refuses
      product bytes. All 98 combined qualification/CLI/host/operational/architecture
      tests pass in 27.627 seconds, without skips. The record contains metadata,
      not original file contents or execution custody; those proofs and full
      qualification remain outstanding.
- **Finite parity compatibility correction:** Review found that the new strict
      parser/comparison used artifact JSON v1, inadvertently rejecting all floats
      and large integers. Live and retained observation comparison now use the
      existing qualification semantic JSON digest. Positive authored subprocess
      and product-reopening cases cover finite decimals, exponent formatting,
      nested numbers and large integers; ambiguous JSON and type-changing results
      still refuse. All 98 combined qualification/CLI/host/operational/architecture
      tests pass in 25.007 seconds, without skips. Full qualification remains open.
- **Offline parity evidence:** Product reopening requires the caller's current
      qualification profile and minimum clean-run count. It reconstructs exact
      verifier/case-map authority and reopens profile, parity, case and process
      records. Commands, integer zero statuses, true validity flags and bounded
      raw outputs must agree; strict parsing and canonical comparison recompute
      every pass. Missing records, changed profiles, excess output and rehashed
      false passes refuse before package bytes. The two-run fixture now records
      typed profiles and the real observation format with injected process results.
      All 97 focused qualification, CLI, host/operational and architecture tests
      pass in 28.737 seconds, without skips. Actual source/launcher custody,
      importer trust and full qualification remain required.
- **Parity result correction:** The filesystem producer now parses strict UTF-8
      JSON, rejects duplicate fields and non-finite values, and compares canonical
      result identities. Python's boolean/number equality can no longer turn
      changed results into passing parity; integer/floating representations also
      remain distinct. Authored subprocess cases prove refusal and preserve valid
      null, whitespace and key-order equivalence. Malformed output bytes remain
      retained with a failed validity flag. All 95 combined qualification, CLI,
      host/operational and architecture tests pass in 21.641 seconds, without skips.
      Offline parity profile/process reopening and full qualification remain open.
- **Packaged-library process evidence:** Every product-reopening run verifies the
      root library's packaged generated-test and smoke process records before bytes.
      Exact plan, integer zero exit status, text outputs, complete passing suite
      cases and observable smoke output are required. Rehashed foreign plans,
      failed/boolean exit statuses, malformed or duplicate case results, missing
      records and blank output refuse. The real local adapter's record writer also
      reopens after scratch cleanup with injected process results; this is not
      native execution proof. All 143 focused tests pass in 23.198 seconds, with
      two skips. Invocation custody, parity and full qualification remain open.
- **Current command authority evidence:** Product reopening requires typed current
      command contracts for exactly the locked Components. Every run checks the
      request builder/sandbox, tools, export shapes and existing action names, and
      reopens exact contract/command/entrypoint records before package reads.
      Missing/extra authority and changed builders, tools, outputs or commands
      refuse. Authored local-command records verify after scratch cleanup; typed
      two-run fixtures cover mandatory composition. All 141 focused tests pass in
      17.946 seconds, with two skips. This does not authenticate launched argv,
      measured executable bytes, historical timing or importer trust; full and
      hosted qualification remain required.
- **Historical build authority evidence:** Every run reopens its exact local
      source index, security request, build intent and grant before package reads.
      Component/source, classification, compiler, privilege and declared-output
      bindings must match the realized plan. Rehashed index substitutions and
      missing second-run records refuse; the real local-command adapter's records
      reopen after scratch cleanup and reject rehashed foreign, revoked or
      privilege-mismatched grants. Expired historical records do not authorize new
      execution. All 140 focused capture, lifecycle, local-command, source-generator
      and architecture tests pass in 16.953 seconds, with two skips. Attributable
      execution time, current builder/command/policy, importer trust and full
      qualification remain required.
- **Complete run membership evidence:** Product reopening derives every clean
      run's ten evidence memberships through the existing qualification validator,
      validates accepted-node custody and binds the generated source tree, SBOM
      and test suite. Two typed library lifecycles with distinct workspaces reopen
      retained products after their byte custody is removed. Missing lifecycle
      records, substituted source BOMs and a foreign workspace claim in another
      clean run refuse before package-byte reads. All 158 combined capture,
      lifecycle, adapter, oracle, delivery, archive and architecture regressions
      pass in 10.504 seconds, with two skips. These contract fixtures do not prove
      native generation, provider authentication or importer admission.
- **Extended capture evidence:** Typed lifecycle reopening reuses the producer's
      existing validators and refuses missing plans, nodes, schedules, memberships
      or context records. Duplicate references decode once and still fail membership
      checks. Independent library acceptance requires exact current lock/oracle
      bindings and retained harness/case/result records; rehashed foreign packages,
      incomplete/duplicate observations and altered results refuse. The authored
      JavaScript fixture reopens actual Node oracle results after package cleanup.
      These focused observations do not prove generated provider qualification or
      importer trust. All 166 combined capture, lifecycle, native oracle, delivery,
      archive and architecture tests pass in 13.100 seconds, with two skips.
- **Capture draft evidence:** The combined capture, lifecycle, archive, delivery
      and library-acceptance regressions pass 153 tests in 6.641 seconds, with two
      platform skips. Root/receipt binding rejects missing records, rehashed foreign
      receipts and run/target/policy/evidence substitutions. The root service fixture
      uses contract stage identities and does not prove native qualification; authored
      local-command and JavaScript fixtures separately exercise retained observations.
      Full required-record closure, current provider authority, publication and
      importer admission remain unfinished. Full-suite and hosted qualification of
      this capture draft remain required.
- **Cargo hosted Windows fixture repair:** Run `34758840357` at `79d49b21`
      failed one Windows shard-3 test during fixture publication, before its
      header/body assertions (2,084 passed, 53 skipped). The test inadvertently
      used its deliberately short 100 ms stall timeout for TLS setup and PUT.
      Publish with the normal timeout and require the exact size-mismatch error
      for header refusal; retain the short timeout for the stalled GET. Production
      transport limits are unchanged. The failed job log is retained, and fresh
      hosted qualification is required.
- **Cargo integration qualification:** Combined delivery and native metadata
      verification at `23529f15c482ada37bbcf66fceb05a8a481db9f0` passes the full
      Python suite: 4,704 tests in 6,241.402 seconds, 30 skips, run
      `20260913T110226Z-989a09`. The terminal ledger and retained stdout/stderr
      sizes and hashes were independently checked; the checkpoint was removed.
      Installed-wheel qualification also passes at that exact revision, run
      `20260913T114836Z-d84e77`: wheel 2,639,338 bytes, SHA-256
      `9c6bd4e1737fdbf079bfe9865f95dce3d1a4e5ee0bd5fecf793abf1b304aeb2a`.
      The retained manifest revision and wheel bytes were checked after cleanup.
      All 51 focused delivery/archive/HTTPS/Cargo/architecture tests pass in
      4.141 seconds. Lint/format (1,018 files), OpenSpec, layout and both authority
      reviews pass. The first documentation render timed out on an unchanged
      sample; the complete retry rendered 121 diagrams from 539 Markdown files.
      Verification passes authority and retains the stale receipt failure and
      three declared skips. Hosted CI remains required before merge. This proves
      the combined helpers, not importer admission, transactional materialization,
      native build execution or independent source-retirement qualification.
- **Native graph verification implemented locally:** Add an internal, read-only check of
      Cargo metadata against explicit reviewed local packages, dependency declarations
      and resolved edges. Require exact roots, names, versions, aliases, dependency
      kinds, target predicates, selected features, workspace/default membership and
      Cargo build/test targets. Exercise real offline metadata from a retained
      workspace, including renamed normal/dev/build dependencies and missing or
      substituted edges. This check must not infer qualification, fetch packages,
      rewrite manifests/locks or retire source. Importer evidence admission and
      transactional materialization remain separate required work. Ten tests pass
      against real Cargo 1.94.1 metadata with a fresh Cargo home and offline locked
      resolution. They cover normal/dev/build aliases, transitive local packages,
      workspace globs, an inactive optional dependency, conditional dependency kinds,
      exact output location, missing tests and opaque package IDs. File inventories
      remain unchanged and Cargo creates no build output. This is metadata proof;
      it does not qualify compiled consumers, provider evidence, toolchain custody,
      source retirement or other platforms. The 11 architecture-boundary tests,
      lint/format (1,016 files), OpenSpec, layout and current driver/documentation
      reviews also pass; 121 diagrams render from 539 Markdown files. Verification
      passes authority and retains the existing stale-receipt failure, with locks,
      provider `none` source intelligence and undeclared HTML artifacts skipped.
      The combined qualification above supersedes this earlier local-only checkpoint.
- **Export-set contract implemented:** Reuse `ArtifactBuildGraph` and its
      exact link closures for ADR 0040's sealed export set. Bind the selected library
      link plan and every library's existing export/import metadata, rejecting absent,
      duplicate or substituted products. Preserve declared non-library dependencies
      and multi-output build graphs. This content contract is not qualification or
      permission to materialize; evidence admission, Cargo bindings, retrieval and
      transfer custody remain required before exposing consumption. The 56 focused
      export-set, graph, library-product, schema and architecture tests pass in
      4.452 seconds; the final seven export-set tests pass in 0.047 seconds,
      including grouped roots with shared dependencies. Lint/format (964 files),
      OpenSpec and repository layout checks pass. The contract is registered in
      current v2 without changing frozen v1. Documentation renders 121 diagrams from
      539 Markdown files; lifecycle and documentation reviews are current.
      `litai verify` passes authority and retains the stale-receipt failure with
      three skips. No provider qualification or retained Cargo execution is claimed.
- **Archive reader implemented:** Add bounded, pinned-byte validation for the
      existing canonical directory ZIP before retrieval can expose any members.
      Reject unsafe paths, cross-platform collisions, links, special modes,
      excessive entries/bytes and noncanonical ZIP encodings. This is a transport
      prerequisite; binding admission, retrieval and materialization remain open.
      The 46 focused archive, remote transport, library export and retained-export
      tests pass in 1.067 seconds. Lint, formatting (1,013 files), OpenSpec,
      repository layout and current lifecycle/documentation reviews pass; documentation
      renders 121 diagrams from 539 Markdown files. `litai verify` passes authority
      and reports the stale receipt, with lock, source-intelligence and HTML gates
      skipped. Full integration and hosted qualification of this reader remain open.
- **Bounded delivery implementation:** Explicit file input and configured HTTPS CAS
      retrieval now feed the canonical directory reader, with caller-selected offline
      policy and byte/entry limits. Reuse the existing evidence store's fixed-origin
      TLS protocol, exact metadata checks, explicit bearer credentials and no-redirect
      behavior. Local input checks refuse aliases, size drift and replacement without
      writing or removing foreign state. All seven delivery tests pass in 0.575 seconds;
      the combined delivery/evidence-store/archive/architecture suite passes 41 tests
      in 3.866 seconds, including actual local TLS and credential-redaction failures.
      Lint, formatting, OpenSpec, layout and current authority reviews pass;
      documentation renders all 121 diagrams from 539 Markdown files. Project
      verification passes authority, rejects the stale receipt, and skips undeclared
      locks/HTML plus provider `none` source intelligence.
      These checks prove delivery integrity only; current
      provider/importer admission, transactional materialization, native Cargo graph
      integration, boundary transfer and full local/hosted qualification remain open.
- **Proposal checks:** Documentation authority is current; 27 documentation Python
      tests, the nine Mermaid parser cases, and full rendering of 121 diagrams in
      531 Markdown files pass. These validate the proposal's repository integration,
      not Cargo bridge behavior or source-retirement acceptance.
- **Depends on:** LIBRARY-ARTIFACT-001, ADOPT-MONOREPO-001
- **Implementation:**
  - [x] Review an ADR for artifact retrieval, target/toolchain identity, Cargo binding, and incremental transfer custody. The maintainer explicitly accepted ADR 0040 on 2026-09-12.
  - [ ] Implement checked-in artifact binding and disposable materialization after design approval.
- **Evidence:**
  - [ ] Fresh offline-model CI checkout resolves exact qualified artifact without ambient cache and rejects identity or toolchain drift.
  - [ ] Retiring the replaced source preserves all retained workspace build and test gates.

### [x] WORKER-HEALTH-001 — Detect worker resource pressure and investigate bounded cleanup candidates

- **Hosted fixture repair (locally verified):** Exact-head run `35069594227` fails the Windows worker-storage fixture because it searches raw JSON for a Windows path whose backslashes are escaped by serialization. The fixture now compares the decoded request role/path mapping exactly, preserving path exclusion from process argv and changed-binding refusal. All 18 focused storage tests pass in 1.113 seconds; the same fixture also passes with explicit Windows drive/backslash bindings on the local host. Lint and formatting pass. This is protocol-fixture evidence, not native Windows execution; a fresh consolidated hosted run remains required. Production behavior is unchanged.

- **Completion implementation (locally verified):** Add deterministic sustained
  CPU, available-memory, paging, progress/queue and GPU classification; ordinary
  high utilization with progress remains healthy, while workload impact, memory
  paging and GPU allocation failure remain distinct. A bounded stdlib receiver
  serves local and exact nonce-bound SSH observations across Linux, macOS and
  Windows; explicit command workers must expose the pressure operation or remain
  unknown. Lifecycle `build`, `test`, `run` and package dispatch now accept an
  explicit private health policy for preflight, active polling and post-failure
  recheck. Retry budgets never reset and active health incidents hold later work
  without cancelling the running task.
- **Cleanup completion (locally verified):** Disk incidents automatically inspect
  configured task-owned top-level roots with time, entry and depth bounds. Links and
  reparse points are skipped, overloaded workers receive shallower scans, and public
  reports retain only opaque target IDs, size, ownership, active-use evidence,
  uncertainty and recovery cost. Active or uncertain targets cannot become an
  executable proposal. `worker cleanup plan` stays read-only; local `apply` requires
  current worker/policy/proposal/target/operation/expiry authorization, revalidates
  the exact target, invokes one configured no-shell tool and remeasures actual free
  capacity. Remote apply refuses rather than acting on controller paths.
- **Completion evidence:** The isolated focused compatibility run passes 123 tests
  and 30 subtests. Pressure, cleanup, CLI/schema/help, lifecycle admission and
  template-skill slices add deterministic coverage for normal busy GPU/CPU,
  sustained overload, unavailable probes, GPU OOM, automatic investigation,
  deadlines, link boundaries, exact authorization refusal, target drift, supported
  tool invocation, post-cleanup measurement, bounded retry and non-cancelling active
  polling. The framework-owned `skills/agent/worker-health` source and initialized-
  project copy are byte-identical. Exact-head hosted and installed-wheel checks remain
  release gates for the integrated stack rather than open design or implementation.

- **Alert history (locally verified):** Add explicitly selected `--alert-state PATH`
  persistence for storage-health inspection. Keep ordinary inspection read-only.
  Bound one private state record to worker/policy/job and the latest observation;
  cap bytes and role/resource entries, expire old history, serialize cooperative
  writers and refuse malformed, foreign-worker or out-of-order state. Emit initial,
  escalation, changed, improvement and recovery events while suppressing unchanged
  classifications despite numeric jitter. Missing measurements cannot manufacture
  recovery; positive not-applicable quota/inode findings must be represented.
  State only controls reporting, never the assessment or dispatch/cleanup authority.
  Cover concurrent updates, finite lock refusal, state/path safety, resets, stale
  observations, no-write default behavior and public human/JSON event output.

- **Alert-history evidence:** All 172 alert transition/state, public health CLI,
  capacity, storage/command receiver, quota, schema/help, cooperative lock,
  orchestration and version-authority tests pass in 32.143 seconds with no skips.
  Tests cover concurrent identical observations producing one initial event set,
  finite lock contention, out-of-order and foreign history, expiry/context resets,
  exact replay, numeric jitter, quota applicability recovery and missing-measurement
  uncertainty. Real disposable state files prove owner-only publication, corrupt
  and oversized preservation, link/hardlink/ancestor refusal, injected write failure,
  late state replacement and owned-stage cleanup. Public CLI JSON/human tests prove
  deduplication and recovery without changing the assessment. The schema registry
  validates history and events; this run also exposed and repaired the missing
  `quota-inodes` finding enum. The final capacity projection now records positive
  observation and inapplicable inode/quota findings so recovery has explicit evidence.
  Live native Windows/Linux state-file qualification, polling integration, pressure
  monitoring and cleanup qualification remain open; these tests do not close the item.

- **Public storage inspection (locally verified):** Add `litai worker health` for one
  exact configured worker and a versioned private capacity/path configuration.
  Derive the effective policy from typed capacity requirements and exact current
  worker/path/command bindings; reject configuration drift and ambiguous JSON.
  Reuse the bounded collector and pure classifier, emit storage-scoped observations,
  decisions, role deficits and actionable human alerts without paths or credentials.
  Inspection performs no dispatch, cleanup, host update, MCP discovery or implicit
  state writes. Missing policy-required measurements remain retry/hold results.
  Qualify public CLI behavior, scope/privacy, no-write refusal and real disposable
  local paths. Pressure metrics, persisted alert deduplication, polling/admission
  integration and automatic investigation remain explicit subsequent work.

- **Design accepted:** The maintainer explicitly accepted
      [ADR 0043](../../decisions/0043-worker-resource-health.md) for 1.1 on
      2026-09-16 UTC. Implementation and qualification are authorized: bounded
      platform observations, role/volume accounting, dispatch and polling,
      deduplicated alerts, automatic read-only investigation, exact cleanup
      authority and measured retry. Acceptance does not authorize live deletion.
- **Next action:** Implement native Unix quota applicability and conservative
      accounting for supported filesystems. Then add
      pressure sampling, public CLI and dispatch/polling integration; cleanup
      keeps its separate gate. Native Linux/macOS/Windows qualification remains
      required before closing the platform implementation item.

- **Capacity foundation locally verified:** Separate versioned private policy and
      observation records leave the hardware inventory wire contract unchanged.
      Explicit workspace/temp/cache/output roles bind fresh measurements to the
      worker, effective policy, private storage-binding digest and optional job
      identity. The pure classifier sums concurrent allocation by physical volume
      and independently by quota domain, applies the maximum shared reserve, and
      preserves a rounded-up free-percentage floor after allocation. Required
      missing measurements exhaust a bounded retry budget before hold; optional
      unknowns remain visible. Read-only admission cannot bypass a required probe,
      but a measured capacity deficit need not block non-allocating work.
      Assessment records bind evaluation time and observation expiry. No probe,
      dispatch, process termination or cleanup is performed by this foundation.
- **Capacity evidence:** All 111 capacity, hardware-inventory, worker CLI/routing,
      Component-worker, wire/catalog and version-authority tests pass in 24.455
      seconds with no skips. The 19 capacity tests cover shared volumes and quotas,
      separate temp exhaustion, inode budgets, explicit unavailable/denied/malformed
      states, required versus optional metrics, changed private bindings, stale or
      mismatched custody, exact boundary arithmetic and canonical numeric limits.
      Actual Draft 2020-12 validation covers policy/observation/assessment wires.
      The initial combined run caught the expected stale lifecycle pin (one failure
      among 111); after review and re-pinning, the complete rerun passes. Lint,
      formatting, OpenSpec, layout, skill checks and documentation rendering (121
      diagrams / 546 Markdown files) pass. Platform collection, live dispatch,
      installed-wheel and exact final hosted qualification are not yet established.

- **Public inspection evidence:** All 151 health CLI, capacity/probe, help/schema,
      repository orchestration and version-authority regressions pass in 30.846
      seconds with no skips. The final 12-test CLI suite also includes a real
      explicit command receiver and refusal after the worker catalog changes
      during measurement. Tests cover input custody, duplicate/unknown fields,
      bounded configuration, derived binding identity, exact job context, visible
      deficits, required versus optional unknowns, human/JSON output privacy and
      suppression of host updates, MCP discovery, journals and telemetry writes.
      Native public CLI inspection passes on configured Linux/macOS/Windows workers
      without creating role paths: Linux and Windows report healthy storage, while
      macOS reports unknown quota support with proceed for an explicitly
      non-allocating policy that makes quota optional. No observation is presented
      as complete CPU/memory/GPU health or dispatch authority. The schema is shipped
      through the v2 catalog and the CLI reference lists the public verb.
      Lint, formatting, OpenSpec, layout, skill admission and full documentation
      rendering pass (121 diagrams / 547 Markdown files). Strict roadmap coverage
      remains 117 open 1.1 items; the peer survey reports no green reviews and no
      collectable worktrees. Persisted deduplication and dispatch/polling remain open.

- **Unix quota work in progress:** Native interfaces distinguish overlapping
      user, group and project limits, including separate byte and inode limits.
      Replace the unreleased single-quota observation with bounded independent
      quota-domain samples before attaching native results. Aggregate each role's
      demand once per applicable domain, preserving independent limits and explicit
      denied/unsupported states; never collapse unrelated quota domains into one
      minimum. Existing ephemeral development observations require fresh collection.
      Add read-only native queries on the same filesystem handle where supported,
      with no quota enable/set/sync operations. Native quota exhaustion and platform
      applicability proofs remain required before closing the feature.

- **Unix quota implementation:** Bounded independent quota-domain observations now
      preserve overlapping byte/inode limits. The classifier includes every bound
      role's demand even when a shared-domain measurement fails and requires a
      recheck for contradictory applicability. Read-only Linux ext queries use the
      same directory handle, filesystem user/group identities, valid-field masks
      and conservative soft-limit headroom. Disabled classes are positively known
      only from class applicability queries; missing identity records remain unknown.
      Active project quotas, XFS, macOS/APFS and unsupported ABIs remain explicit.
      No quota-setting, enable/sync, mount or live cleanup operation was performed.
- **Unix quota focused evidence:** All 62 focused capacity, native quota, storage
      and command-receiver tests pass. Fresh native SSH measurements and injected
      stalled-probe deadlines pass on Linux, macOS and Windows. The Linux ext worker
      positively reports disabled quota classes; macOS remains unsupported, Windows
      retains caller-available quota accounting. Real active-quota exhaustion,
      dispatch admission and remaining platform coverage still block full closure.
- **Unix quota regression evidence:** All 143 capacity, native quota, storage,
      process-tree, bounded-process, worker routing/inventory, Component lifecycle
      and version-authority tests pass in 18.543 seconds with no skips. A broader
      process-site check exposed an unnecessary local spawning wrapper; the adapter
      now supplies an unbuffered subprocess factory directly to the bounded runner,
      which retains process-tree ownership. Lint, format, OpenSpec, repository
      layout, skill admission and 121-diagram/547-Markdown rendering pass. The strict
      roadmap still reports 117 open items, all targeted to 1.1; none is closed by
      this partial implementation. The end-of-cycle peer survey reports no green
      reviews and no collectable worktrees; 80 retained branches remain untouched.

- **Hosted qualification follow-up:** Run `35059606583` at diagnostics commit
      `045bf442` finished with 11 successful jobs, one macOS/Python 3.14 failure and
      three cancelled jobs. Its 4,269-test run reported one error in
      `test_all_reviewed_targets_pass_with_standard_harness`: retained native file
      capture exceeded the pinned-input per-file limit. Repair the owning native
      capture boundary and rerun exact-revision qualification; no release readiness
      is inferred from local worker-health tests or the still-running baseline.

- **Command receiver locally verified:** A dedicated health command and explicit
      credential-environment mappings now bind private storage configuration.
      Lifecycle argv and credentials remain separate; absent health capability is
      unsupported and missing required mappings refuse before launch. Local, SSH
      and command requests share a versioned bounded envelope containing exact
      worker/policy/job identities, platform, deadline, role paths and nonce. The
      stdlib receiver validates the envelope and actual OS before measurement;
      its watchdog obeys the tighter request/command deadline without resetting
      elapsed input time. Response custody uses the complete request digest.
      The bundled module has an explicit stdin receiver entrypoint. The
      [private storage protocol](../../architecture/worker-storage-protocol.md)
      documents provider behavior; public health CLI/dispatch integration is pending.
- **Command evidence:** All 137 command receiver, storage/capacity, process,
      worker inventory/CLI, lifecycle dispatch and wire/schema tests pass in 29.635
      seconds with no skips. The ten command tests include a real shell-free
      receiver, minimal credential forwarding, required versus optional mappings,
      command/mapping drift, private input bounds, malformed context/platform
      refusal, response substitution, enforcement of a shorter request budget and
      immediate timeout exit when no reporting thread can start under pressure.
      The strengthened protocol also passes native SSH measurements on macOS,
      Linux and Windows (0.265 / 1.770 / 4.297 seconds) and request-bound timeout
      responses for injected stalled measurements (0.444 / 0.758 / 5.483 seconds).
      No native directories were created or cleaned. All 12 final version-authority
      tests pass (10.462 seconds), as do lint, formatting, OpenSpec, layout, skill
      admission and documentation rendering (121 diagrams / 547 Markdown files).
      Documentation validation caught an invalid new roadmap fragment; correcting
      it restored the authority gate. Verification still reports the stale full-test
      receipt, with explicit skips for unconfigured locks, source intelligence and
      HTML artifacts. The peer survey found no green review to land. These read-only
      checks do not qualify quota exhaustion, dispatch, installed-wheel behavior or
      cleanup, and WORKER-HEALTH-001 remains open.

- **SSH storage collection verified:** The exact configured SSH transport sends
      bounded private requests over stdin, keeping role paths out of process
      arguments and raw diagnostic traces. An optional private Python executable
      participates in the bindings identity. The same nonce/role/platform response
      validation applies locally and remotely; transport failure is explicit.
      The stdlib receiver starts a watchdog before input/measurement and preserves
      it through output. A request-bound timeout response avoids Windows SSH shells
      collapsing child exit statuses; a second finite stop bounds a blocked timeout
      response. Input writers are bounded and owned descendants retaining stdin are
      stopped before process ownership is released.
- **Native SSH evidence:** Read-only probes of existing root directories on the
      configured macOS, Linux and Windows workers returned measured capacity for
      four roles sharing one volume (0.239 / 1.734 / 4.331 seconds respectively).
      An injected stalled measurement returned validated `timed-out` samples on
      every platform (0.452 / 0.695 / 4.156 seconds including transport/startup).
      No target directory was created, scanned or cleaned. One other Windows
      endpoint refused its SSH key check; trust configuration was preserved and
      the failure remained unreachable. This proves remote measurement and finite
      failure reporting, not real quota exhaustion, dispatch or cleanup behavior.
      Native results are retained in private diagnostic state without hostnames,
      raw paths or error text. Command workers use the separately bound health
      operation above; their lifecycle dispatcher never implies health capability.
- **SSH regression evidence:** All 146 storage/capacity, bounded-process,
      hardware/CLI, schema, toolchain, Git-lineage, diagnostic and Rust/JavaScript
      regressions pass (50.258 seconds, no skips). After adding explicit refusal
      for a worker endpoint unsupported by the shared SSH transport, all 47 focused
      storage/capacity/process tests pass (8.170 seconds), as do 12 final version-
      authority tests (8.586 seconds). Lint, formatting, OpenSpec, repository layout,
      skill admission and documentation rendering (121 diagrams / 546 Markdown
      files) pass. Authority verification passes; the full-test receipt is stale.
      Locks, source-intelligence and HTML verification explicitly skip because none
      are configured. The peer survey found no green review to land and preserved
      all branches/worktrees. These results do not close WORKER-HEALTH-001.

- **Local storage collection verified:** A stdlib-only local worker probe uses
      the existing bounded process runner with bounded private request data and
      output, no diagnostic command/payload retention, and child-side filesystem
      calls. Private absolute role paths plus exact worker configuration bind the
      effective policy digest; nonce-bound responses retain only role aliases and
      opaque volume identities. Unix probes use caller-available bytes/inodes;
      Windows probes use caller-visible capacity and explicit volume failures.
      Unix quota accounting remains unsupported and is never substituted with
      unlimited capacity. SSH/command extensions and evidence are recorded above;
      neither substitutes controller-local measurements for a remote worker.
      Failed attempts remain observations even when they expire before completion.
      Default process diagnostics remain enabled for other callers.
- **Local storage evidence:** All 85 storage, capacity, bounded-process, worker
      inventory/CLI and wire/schema tests pass in 23.314 seconds without skips.
      Disposable local fixtures exercise real measurement, preserved files and
      missing directories, stopped timeout/output-flood children, late failure
      round trips, private-data exclusion and malformed/substituted responses.
      Portable native-API fixtures cover unprivileged Unix counters and Windows
      caller quota/volume-denied results. Windows API fixtures are not native
      Windows qualification. The 12 version-authority tests also pass (9.494
      seconds), as do lint, formatting, OpenSpec, layout, skill admission and
      documentation rendering (121 diagrams from 546 Markdown files). Project
      authority validation passes; the release roadmap still has 117 open items,
      all targeted to 1.1. The peer survey found no green review to land; existing
      branches and worktrees remain preserved. Unix quota detection, pressure
      metrics, CLI/dispatch, investigation/cleanup and final
      hosted qualification remain open.

- **Observed local incident (2026-09-16 UTC):** The active workspace volume has
      7.4 GiB available, 0.8 percent of capacity. A 25-second bounded, read-only
      scan of the two task-owned object roots found about 969 MiB of staged tools
      in each, plus 201 MiB of bytecode caches and 128 MiB of lineage cache. These
      remain protected while qualification runs; no target has deletion approval
      or adequate inactive-use proof. Avoid additional build allocations, retain
      active work and remeasure after owned temporary workspaces finish. This is
      manual diagnostic evidence, not implementation of the accepted health design.

- **Release target:** 1.1.0
- **GitHub issue:** [#440](https://github.com/NVIDIA-dev/literate-ai/issues/440)

- **Priority:** P1
- **Owner:** worker preflight, selection, polling and distributed agent skills
- **Direction:** Track GitHub issue #440: detect disk and sustained resource pressure before and during jobs; report incidents and automatically investigate task-owned cleanup candidates.
- **Conclusion:** Python owns bounded portable observations, classification and dispatch gating; a thin distributed skill routes investigation. Discovery is read-only; deletion requires current authorization for exact targets.
- **Depends on:** none
- **Implementation:**
  - [ ] Inspect workspace, temp, cache and output volume byte/percentage, quota and inode headroom against configured footprint and reserve on all supported platforms.
  - [ ] Sample bounded CPU, memory, paging, progress and applicable GPU metrics; classify sustained overload separately from normal utilization and unknown probes.
  - [ ] Integrate preflight, selection and active-job polling with deduplicated alerts, recovery, critical-headroom dispatch holds and bounded retries.
  - [ ] Automatically scan known task-owned cache/temp locations on disk incidents with deadlines, link/reparse refusal, ownership and active-use evidence, measured size and recovery cost.
  - [ ] Require exact cleanup authorization, use supported tools, and remeasure capacity before retry; package the thin worker-health skill without a daemon.
- **Evidence:**
  - [ ] Portable fixtures prove capacity, quota/inode, separate temp disk-full, sustained pressure, GPU OOM and denied/stale/unavailable classifications.
  - [ ] Tests prove automatic bounded investigation, visible deduplicated alerts, recovery, dispatch holds, authorized cleanup only and measured retry decisions.
  - [ ] Distributed catalog and worker workflow tests pass without private identities, credentials or process arguments.

### [x] SAMPLE-COVERAGE-001 — Assert product features in spec-driven samples

- **Priority:** P1
- **Owner:** framework conformance samples
- **Direction:** Samples the spec-driven suite runs must cover a product feature. They are not tutorials, and adoption or native handoff teaching stays out of them.
- **Conclusion:** Eight feature samples were wired to the hello lifecycle handler, so the suite never asserted their product behavior. Dedicated handlers now check each pinned oracle. hello-component remains the lifecycle proof. backend-base, frontend-base, and webmcp-page were unharnessed teaching peers the suite was supposed to run; they now have closed contracts and harness files. Ordering is exceptional because diagnosis had to identify which samples the suite actually executes before the queue item could name the boundary.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Rewire feature samples off the hello scenario onto handlers that match their pinned oracles
  - [x] Harness backend-base, frontend-base, and webmcp-page to closed contracts
  - [x] Remove tutorial and onboarding wording from samples the suite runs
  - [x] Record the sample-to-feature inventory
- **Evidence:**
  - [x] Conformance acceptance and host-recipe tests pass for the rewired samples. `tests.conformance.test_sample_acceptance_interfaces`, `NeutralSampleLadderTests.test_all_host_recipes_compose_from_specs_and_real_flavors`, `test_freebsd_recipes_keep_native_flavor_and_exclude_foreign_samples`, and `test_derived_starter_oracle_matches_the_repository_greeting_card` passed on the make-managed interpreter. `make format-check` and `make lint` passed.

### [x] RELEASE-GATE-VALUE-001 — Inventory release gates and remove duplicate or ineffective blockers

- **Priority:** P0
- **Owner:** release policy, project verification, CI and agent workflow owners
- **GitHub issue:** [#538](https://github.com/jordanhubbard/literate-ai/issues/538)
- **Goals:** PROJECT Goals 1, 4 and 6; [complete gate inventory](../../development/release-gates.md).
- **Direction:** The owner requests a complete inventory and removal of duplicate gates and gates with no measured historical bug-finding value, including framework-owned gates.
- **Conclusion:** Follow GitHub issue #538. Attribute first-discovered bugs to exact gates, distinguish unknown history and setup errors, remove unproductive acknowledgement and repeated execution without dropping actual authority identities or meaningful security/product checks.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Publish a complete current gate inventory and historical-finding ledger linked to #538.
  - [x] Remove demonstrated ineffective or redundant gate enforcement and reconcile its owning policy, code, tests and skills.
- **Evidence:**
  - [x] Focused preimage/refusal and positive controls, affected broader regression/security, consolidated source review and normal exact-head/default-branch delivery; retain all prior failures.

Focused evidence: advisory-marker positive/refusal controls (2), real Make preflight
tripwires (2), native-template update (3), reparenting (2), refresh CLI (2),
CI selection/action policy (16) and
reviewed source acceptance pass. Structural project validation passes while
truthfully reporting the old narrative marker stale; runner identity remains
unchanged and the reviewed driver identity was recorded through the supported tool.
At this focused checkpoint, full platform CI, affected broader security/installed
regression and landed-main admission remained open. Configured-worker selection refuses an invalid unsorted
private catalog; no catalog mutation or duplicate full suite on the light-duty
host is claimed. Historical failures and reviewer findings are retained in #538.

Qualification follow-up at `a2d45f355`: retained full-CI failures expose two
obsolete narrative-refusal assertions and high npm advisories GHSA-w3gc-668g-rf8f
(cross-spawn 7.1.0) and GHSA-hrxw-jjj6-2g2j (DOMPurify 3.4.17). Repair the
affected tests while keeping real structural rejection, and minimally pin the
first patched dependency versions. Preserve the running matrix and original
failures; require focused proof before broader qualification resumes.

Focused follow-up: original-adoption controls pass 12/12; verification controls
pass 4/4, including advisory marker acceptance and an actual broken-reference
refusal. Exactly cross-spawn and DOMPurify lock records change; original
platform metadata is preserved. Unchanged dependency audit passes. Targeted
independent delta review accepts these corrections and their finding records.
The local browser import attempt remains a retained setup failure. Successful
hosted documentation, security and installed-wheel gates supersede that attempt
for this candidate.

Resulting-main admission: [PR #539](https://github.com/jordanhubbard/literate-ai/pull/539)
landed reviewed head `8a2ea4d5c716daa6e48c61425b8afd00bad64d79` at
`92a07d87b98a4596c05e6dcbd8455c8b27b9f82e`. All 24 jobs passed at the
[qualified review head](https://github.com/jordanhubbard/literate-ai/actions/runs/48006377460)
and all 24 passed on [resulting main](https://github.com/jordanhubbard/literate-ai/actions/runs/48019544834).
Their source trees are identical (`7041ad4ac9cf345e996dc1aaafcab1f642b2bd6d`).
The separate website build and publication also passed as recorded above. Original
failed runs, focused checker/setup failures, security findings and review
corrections remain retained in #538. This completes the gate audit; unrelated
native SDK, release, installation and product acceptance obligations remain open.

### [x] SAMPLE-COVERAGE-002 — Restore base-sample contracts beside closed interfaces

- **Priority:** P1
- **Owner:** framework conformance samples
- **Direction:** Restore the HTTP/MCP request-isolation and JavaScript lock-rejection contracts that the new base-sample oracles replaced, and keep the new closed interfaces beside them.
- **Conclusion:** A scalar mapping must not stand in for an existing feature. The local-id status mapping and landmark rendering stay as closed interfaces. Request isolation stays open until a generated HTTP or MCP service is exercised. Language rejection is bound to the real lock path when that path rejects a non-JavaScript selection; otherwise that item stays explicitly open. WebMCP keeps its tool-registration and page-usability requirement and adds the title field contract beside it.
- **Depends on:** SAMPLE-COVERAGE-001
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Restore backend, frontend, and WebMCP requirements and add closed interfaces alongside them
  - [x] Stop claiming request isolation or language rejection from a scalar result field
  - [x] Re-pin the lifecycle driver, sample test runner, and documentation authority after review
- **Evidence:**
  - [x] Acceptance and host-recipe tests pass, and driver, runner, and documentation reviews are current. `tests.conformance.test_sample_acceptance_interfaces` and `test_all_host_recipes_compose_from_specs_and_real_flavors` passed. `make lint`, `make driver-review`, `make runner-review`, and `make documentation-review` are current. Driver `sha256:96fba57af237dc6e4d5d530d0b6896e2da2f55b28a17897d86e7a20db76f05b1`, runner `sha256:a715508b30a85909fa3e89d82f206c5f4c49adef8d27f411aca97999edbafa77`, documentation `sha256:02c24a57b77f70dccc95cbfac5d4ebe1fc1d89cf91f48affd01cef148b5225c2`.

### [x] JAVASCRIPT-SYNTAX-001 — Bind JavaScript syntax admission to explicit grammar and package context

- **GitHub issue:** [#536](https://github.com/jordanhubbard/literate-ai/issues/536)
- **Priority:** P1
- **Owner:** JavaScript portable application skill and maintained syntax-check callers; PROJECT Goals1/4/5
- **Direction:** Resolve upstream GitHub issue536, exposed by Aviation640: ambiguous JavaScript filename checks can report success without proving intended grammar.
- **Conclusion:** Require authoritative module grammar/package context and bounded nonexecuting valid/invalid controls; refuse unknown context or dishonest carriers. Preserve source/tool custody, normal build/test/smoke/acceptance and immutable historical evidence. Scope descendant pin updates separately.
- **Depends on:** none
- **Completion prerequisites:** none
- **Implementation:**
  - [x] Update the owning skill with explicit artifact grammar, effective package context and selected-carrier control requirements.
  - [x] Audit the five maintained callers and bind corresponding checks without rewriting application module type or relaxing source-custody contracts.
- **Evidence:**
  - [x] Qualify CommonJS and ESM valid/invalid nonexecuting controls, an always-success carrier, unchanged source/tool pins and bounded failures. Verified on Linux Node `v22.23.5` across `tests/critical/test_javascript_syntax_admission.py`, `tests/smoke/test_javascript_generation_self_check.py`, `tests/critical/test_javascript_builder.py`, `tests/e2e/test_rust_javascript_builder.py`, `tests/smoke/test_javascript_generated_drivers.py`, `tests/smoke/test_javascript_library_acceptance.py`, `tests/smoke/test_javascript_library_imports.py`, `tests/critical/test_guarded_builder.py`, and `tests/smoke/test_standard_command_projection.py` (0 failures).
  - [x] Pass skill identity/template, focused regression and required review/lifecycle/CI/delivery; report unresolved callers and no descendant pin change. PR #541 (`a25455606`, merged as `d86b226e9`) passed GitHub CI (11 success, 2 skipped, 0 failed); verified locally with `tests/smoke/test_agent_skill_catalog.py`, `tests/smoke/test_agent_skill_catalog_template.py`, `tests/smoke/test_app_stack_skills.py`, `tests/smoke/test_packaged_skills.py`, `make skills-check`, `scripts/wheel_smoke.py`, and current driver/runner/documentation reviews; no unresolved callers remain and no descendant pin was changed.

Current candidate work includes skill1.4.13 and its byte-identical initialized
copy, plus a shared bounded parser admission helper and adoption in the guarded
JavaScript and Rust/JavaScript builders, the Standard npm lifecycle and both
generated tree-build drivers. CommonJS/ESM grammar is explicit;
ambiguous `.js` requires a typed, owned package scope. Valid controls contain a
throw that must never execute; opposite-grammar controls must fail with a syntax
error. The controls and artifact bytes share a finite operation budget and exact
carrier/environment. Original authorization and tool/source guards remain.

The standalone builder seals the bytes it checked and the exact package bytes
that established their grammar. Nested ESM scopes survive artifact relocation.
The composite builder retains package scope within its declared relocated
frontend subtree; an enclosing context that would be lost is visibly refused
before backend compilation. It preserves exact compiler-consumption accounting
and includes consumed package metadata in the artifact manifest. Neither adapter
silently invents CommonJS intent for an untyped `.js` source. Missing producer
grammar remains a visible authority failure rather than an inferred default.

The npm lifecycle now checks the actual artifact copy using the admitted Node
binding, explicit package grammar, one bounded syntax budget, positive/negative
carrier controls and source/artifact currentness checks. Its cache policy changes
so older filename-only artifacts are not reused as new syntax admission. Existing
dependency replay, source guards and captured process-observation schemas remain.
Six focused npm lifecycle cases pass, including real native Node for all three
module extensions with isolated mocked dependency installation, false-success
refusal and artifact mutation refusal. This is not a live registry or full native
lifecycle receipt. The initial lint-only misplaced-test-block failure was retained
and corrected before any npm tests ran.

A focused real-parser frontend rejection regression now preserves the existing
`builder.rust_javascript_frontend_check_failed` error code. Its pre-repair
`BuildError.message` AttributeError and the separate runner-help/no-match probe
are retained distinctly. Only the affected maintained case was rerun and passed;
the six npm checks remain valid at unchanged inputs. This focused result does
not renew the full project receipt.

The generated commands in `adapters/multi_entrypoint_build.py` and
`adapters/standard_project.py` now embed the maintained parser, bounded process,
process-tree ownership and diagnostic code into a private inline package. They
run under the selected Python with standard-library dependencies alone; neither
an ambient framework import nor a separately implemented parser is required.
Both qualify a private source copy, preserve nested package bytes and publish
only identical declared exports. Existing original-source and exact tool-file
identities are checked around the parser calls; source/application code is not
executed by syntax admission.

Four focused methods, each exercising both generated drivers under Python
`-I -S`, pass: actual CommonJS/ESM parsing with nested package contexts, unknown
context refusal, real syntax rejection with no published output, and refusal of
an always-success carrier. The existing isolated non-JavaScript multi-entrypoint
check passes; all three factory regressions pass. The local command adapter
selection completes six cases with five passes and one declared platform skip.
These bounded results do not substitute for broader regression or target-platform
qualification. No descendant Standard pin, historical promotion record, global
tool or installed runtime has changed. Original failure evidence is retained.

The consolidated source review at4255f5ecb found two control-validation gaps:
nonquiet target success and signal/abnormal negative-control status. Both are
corrected: target success requires empty output streams and the negative control
requires an ordinary positive exit status. All11 focused parser methods and the
four generated-driver methods pass after those corrections. Original review
findings remain retained. Independent follow-up accepted those control fixes at
`cbc48e5d1`; subsequent generated-command transport changes require their own
focused review and canonical driver-pin recording before delivery.

The typed library-chain regression then exposed an integration failure before
build execution: the embedded driver exceeded the existing 4096-character
per-argument limit. JavaScript commands now carry a small loader and bounded
payload chunks, verifying the reconstructed payload hash before execution. The
existing argument count/length limits and ordinary argument positions remain
unchanged. Non-JavaScript drivers retain their smaller payload. Five focused
methods exercise both JavaScript drivers under isolated Python, including typed
command role/bound validation and altered-payload refusal. The library fixture
also now explicitly declares its authored CommonJS intent before source
registration; the original unknown-grammar rejection is retained, and production
does not infer a module type. Both native library-chain methods pass, including
transitive imports and cache reuse. The isolated multi-entrypoint and C++
factory compatibility checks both pass. These results remain separate from full
lifecycle acceptance.

All five inventoried production callers are now integrated in source. Current
receipt, broader regression, consolidated independent review, reviewed driver
identity, exact CI and delivery remain open. A source inventory cannot establish
that external/private, dynamically composed or immutable historical callers have
adopted the change.

Focused evidence: the repository-managed `make python-check` selection
`test_javascript_generation_self_check.py` passes all seven methods on native
Node26.8.1, including the two explicit grammars, opposite-grammar controls, invalid
JSX and dishonest-carrier witness. Ruff formatting/lint and the manually requested
`make skills-check` pass for canonical/initialized skill copies. These are selected
fixture and static skill results, not production caller/native-matrix or full
lifecycle acceptance. The initial ambient-Ruff command-not-found127 is retained
as missing setup; repository-managed session prerequisites then passed unchanged.

Verification reconciliation: an ambient installed CLI reports two failures,
`authority` and `receipt`, both from its obsolete mandatory narrative-marker
expectation. The candidate-managed CLI instead passes structural authority with
the narrative marker advisory and reports only genuine `project.test_receipt_stale`.
The owner-approved gate simplification is preserved; no marker, gate policy or
receipt is rewritten. Selected seven-test evidence does not renew the configured
full project receipt. Broader regression, current receipt, independent review,
CI/delivery remain open; the five current-source caller integrations above do
not establish these broader acceptance gates.

### [x] AGENT-BOOTSTRAP-001 — Bootstrap generated agent instructions before requiring LitAI

- **Priority:** P1
- **Release target:** 1.5.0; new work, with no change to recorded 1.4.0 goals
- **GitHub issue:** [#332](https://github.com/jordanhubbard/literate-ai/issues/332)
- **Owner:** generated AGENTS.md, CLAUDE.md and SKILL.md entry points, and the project-owned setup route
- **Direction:** A contributor opening a generated project on a fresh machine must reach a maintained setup path before the first `litai` command. The route must work without LitAI, identify the project's pinned framework requirement, and preserve downstream instructions and lifecycle pins.
- **Conclusion:** The generated SKILL.md currently starts at `litai doctor`; the existing framework getting-started guide explains installation but is not reachable before that command. Add a small provider-neutral bootstrap route to the generated entry points and carry it through initialization, adoption and update without silently changing an installed runtime or Standard binding.
- **Depends on:** none
- **Completion prerequisites:** none
- **Next action:** Qualify the reconciled current-main composition, review its source and installed-wheel evidence, then pass exact-head/resulting-main CI before closing #332.
- **Current integration:** The contributor head `a35983bb912d6dd0ca0dd2a04dfd77f8fd401420` is composed with main `638845ec00272776ae4644944d6e1dec4b1c4ff6`. All newer roadmap entries are retained. The already-qualified main continuation interpreter binding supersedes the contributor's duplicate fixture change. Combined-source qualification remains open.
- **Current local evidence:** The combined tree passes 41 bootstrap, agent-entrypoint, project-index, source-materialization, OVA and update controls on macOS/Python 3.14, plus Ruff lint/format and skill admission. The contributor source changes were independently reviewed during composition before renewing the lifecycle-driver pin. Full regression, noneditable wheel qualification and exact-head/resulting-main integration remain required.
- **Implementation:**
  - [x] Route generated agent entry points to bootstrap before invoking LitAI, while preserving custom downstream instructions. PR #333 at `1ec47f356` adds the route to generated SKILL.md and starter documentation; installed initialization and adoption retain authored AGENTS.md bytes.
  - [x] Provide an isolated installation and current-runtime check that reads the project's pinned framework identity without LitAI and reports unavailable wheel, checksum and access failures clearly. The standard-library script checks the manifest pin and selected runtime without mutating either and verifies an explicitly supplied wheel SHA-256 before installation.
  - [x] Keep the recommended `.litai-venv/` outside project source authority. A no-Git project previously inventoried `.litai-venv/bin/litai` as retained source; generated Git ignore rules and the retained, source-to-specification, source-index, materialization and OVA inventories now exclude this local tooling directory. The no-Git regression verifies the application file remains included.
- **Evidence:**
  - [x] Installed generated-project journeys cover missing CLI and incompatible existing runtime on POSIX and native Windows without mutating project pins. The exact-head `1ec47f356` Linux ARM64 wheel check and full-platform run 42206249606 report route, ready, missing and forged-pin incompatible states; the Windows installed-wheel log reports all four true and verifies unchanged manifest and AGENTS.md bytes.
  - [x] Initialization, adoption and update retain the bootstrap route and preserve custom agent instructions. Focused generated-project and update tests pass at `1ec47f356`, with the installed-wheel adoption check preserving the original AGENTS.md.
  - [x] Bootstrap-environment custody controls pass locally: 26 bootstrap/source-inventory/conversion tests and six project-index/materialization/OVA tests, including the no-Git source exclusion. This source change still needs exact-head installed and platform qualification.
  - [x] Independent review, exact-head CI and noneditable installed distribution checks pass before closure. PR #333 (`a8c01904a`, merged to `main` as `21a61b4a1`) passed exact-head GitHub Actions CI run `48511036300` (13/13 checks passed); verified locally on Linux with `tests/smoke/test_bootstrap_litai.py`, `tests/e2e/test_native_project_bootstrap.py`, full noneditable wheel qualification (`scripts/wheel_smoke.py` at `64b2dfa00`: `ok: true`, `installed_agent_bootstrap: {route: true, ready: true, missing: true, incompatible: true}`), and current driver/runner/documentation reviews.
