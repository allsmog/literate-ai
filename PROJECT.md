# Literate AI — Project Requirements and Completeness

This document is the durable, root-level source of truth for what Literate AI is for
and how complete its implementation is against that purpose. It sits above every file
in `docs/`: a document under `docs/` may detail or justify a decision, but the goals and
completeness state recorded here are authoritative. `docs/roadmap/active-work.md` is the
tactical execution queue beneath this document — every item there should trace back to a
goal recorded here, and a new goal recorded here should either extend that queue or, when
its rationale and acceptance contract cannot stay readable as one queue item, spawn a
detailed plan under `docs/roadmap/` per `skills/agent/record-user-directed-work/SKILL.md`.

Before authoring or changing a Component, Flavor, or skill, read this document first.
If this project declares a blocking dependency below that is not yet satisfied, stop and
say so explicitly (for example: "I need `<repository>` to have its own `PROJECT.md`
goals finalized before I can start this work") rather than proceeding around it.

## Goals

Literate AI is a provider-neutral release-engineering and SDLC harness for
specification-led software: a Component's Markdown specification is the durable
authority for its observable behavior, and every coding-CLI-generated source tree is
disposable output. The framework's own goals are:

1. Adopt existing repositories into an evidence-gated SDLC while preserving native
   source, build, tests and CI. In-place adoption is the primary path; contained
   onboarding remains an active deliverable under `SDLC-001`. `litai onboard create`
   plans and scaffolds a new tree with workflow, receipts, and release protocol;
   explicit conversion remains an optional capability; `verify`, `lock`, `plan`, and
   `rebuild` prove when that tree is valid, and `release` cuts a versioned line.
   Framework and derived-project releases follow Semantic Versioning: each published
   release has an immutable version tag on its `release/<major>.<minor>.x` branch,
   selecting the exact qualified commit. Current user documentation, introductions and
   release collateral are reviewed and qualified with that same source revision.
2. Let a human-readable Component/Flavor/skill/workflow/routing specification fully
   determine generated application behavior, independent of which coding CLI or model
   performs the generation. This arrives in waves as models improve; it is not the
   current differentiator.
3. Keep generation correct across the full range of supported coding CLIs and model
   quality tiers — see "Generate correctly across every model, not just the strongest
   one" in `SKILL.md`. A defect traced to underspecified authority is fixed in that
   authority, not tolerated as model variance.
4. Give every generated artifact an unbroken, independently verifiable evidence chain
   from specification through lock, generation, build, and acceptance.
5. Support a growing set of first-class implementation-language Flavors
   (currently C++, Elixir, Go, JavaScript, Python, Rust, Swift, TypeScript, Zig) and
   build-system Flavors (currently Bazel, Make) with the same generation, lock, build,
   and acceptance rigor for each.
6. Let a project inherit and extend another project's Components, Flavors, and skills
   through the repository lineage/DAG mechanism, so framework and derived-project
   authority stay composable rather than duplicated.
7. Let presentation work choose an ecosystem-appropriate artifact without surrendering
   repository ownership: PowerPoint and Google Slides remain supported, while Rich
   HTML5 presentation authoring generalizes browser-native, self-contained,
   component-aware decks from the qualified conference-deck reference implementation.
8. Keep all Literate AI-owned files for each derived project beneath that project's
   `litai/` subdirectory, including framework configuration, specifications, skills,
   workflow/routing authority, locks, receipts, framework documentation and managed
   runtime/cache/build state. Application-owned files retain their native layout;
   externally required root discovery files are minimal delegates into `litai/`.
   Existing derived projects require a supported migration that preserves custom
   content and source custody and renews affected lifecycle evidence.

## Dependencies

None. Literate AI is the root framework; other repositories depend on its released
authority, not the reverse. A project that adopts Literate AI records its own
`PROJECT.md` with a blocking dependency on this repository's release state when its own
goals require a specific unreleased Literate AI capability.

## Completeness

The [task-oriented skill catalog](docs/user/skills.md) enumerates the canonical skills
in the reviewed development tree, supporting Goals 1, 2, 5 and 6. The
[Google skills assessment](docs/architecture/google-skills-assessment.md) records
composition lessons and proposed adaptations separately from delivered capabilities.

Authored, inheritable framework Component and Flavor inventory:

| Category | Current count | Notes |
| --- | --- | --- |
| Language Flavors | 9 (`lang-cpp`, `lang-elixir`, `lang-go`, `lang-javascript`, `lang-python`, `lang-rust`, `lang-swift`, `lang-typescript`, `lang-zig`) | Each pairs a language Flavor with a portable-application skill and a native/tree build strategy. Bare selectors (`+cpp`) still resolve. |
| Build-system Flavors | 6 (`build-bazel`, `build-cargo`, `build-cmake`, `build-make`, `build-mix`, `build-repo-man`) | Goal 5 treats Bazel and Make as the first-class pair; Cargo, CMake, Mix, and repo-man remain cataloged. |
| OS Flavors | 3 (`os-linux`, `os-macos`, `os-windows`) | Linux, macOS, and Windows host/target support; FreeBSD native worker support tracked under 1.5.0. |
| Packaging Flavors | 9 (`package-apt`, `package-brew`, `package-cargo`, `package-chocolatey`, `package-conan`, `package-npm`, `package-pip`, `package-winget`, `package-zip`) | Canonical axis-prefixed names; no flat alias directories beside them. |
| Toolchain Flavors | 4 (`toolchain-zig-cc`, `toolchain-swift-apple`, `toolchain-swift-linux`, `toolchain-swift-windows`) | Cross- and native-toolchain bindings. |
| UI / deploy / accel / doc | `ui-react`; `deploy-docker`; `accel-nvidia-cuda`, `accelerator-cpu`; `doc-google-workspace`, `doc-microsoft-365` | Cataloged, not all first-class in Goal 5. |
| Framework Components | 7 (`backend-application`, `document-pair`, `frontend-application`, `invoice-service`, `literate-ai-overview`, `mcp-application`, `money-calculation`) | Reusable, inheritable authority under `components/`. |
| Samples | Non-inheritable demos under `samples/`, except `hello-component` (the inheritable starter `litai init` seeds). | Conformance and capability-matrix fixtures. |

## Current work

The live execution queue lives in [`docs/roadmap/active-work.md`](docs/roadmap/active-work.md),
governed by [`docs/roadmap/release-goals.json`](docs/roadmap/release-goals.json).
Detailed chronological CI-run and checkpoint notes from `1.4.0` development are
archived in [`docs/history/project-status-log-1.4.md`](docs/history/project-status-log-1.4.md).

Active top-level threads:

- **1.4.0 release convergence (`release/1.4.x`):** 1.3.1 is the latest published release.
  Linux `1.4.0` release gates are verified on `release/1.4.x`; remaining `1.4.0`
  manifest blockers are native Windows wheel timing evidence
  ([WIN-GATE-001](docs/roadmap/active-work.md#win-gate-001-retain-native-windows-wheel-timing-evidence))
  and native Windows/macOS verification for runtime capability bindings
  ([RUNTIME-CAPABILITY-ENV-001](docs/roadmap/active-work.md#runtime-capability-env-001-bind-declared-runtime-capability-variables-to-accepted-provider-artifacts)).
- **1.5.0 release velocity, pruning, and subtraction (`VELOCITY-001`):** Tracked in
  [1.5.0 velocity and pruning plan](docs/roadmap/1.5-velocity-and-pruning.md) and
  [pstack comparison assessment](docs/architecture/pstack-comparison-assessment.md) under
  Goals 1–5 without blocking `1.4.0` convergence:
  - [TIER-QUAL-001](docs/roadmap/active-work.md#x-tier-qual-001-move-non-core-language-and-os-qualification-to-tiered-on-demand-profiles) (tiered on-demand CI & Flavor qualification)
  - [RELEASE-SCOPE-001](docs/roadmap/active-work.md#x-release-scope-001-bound-release-cycles-with-scope-freezes-wip-caps-and-patch-id-evidence-reuse) (scope freezes, WIP caps, and patch-id evidence reuse)
  - [EARLY-PRUNE-001](docs/roadmap/active-work.md#early-prune-001-add-upstream-source-level-pruning-adversarial-interrogation-and-2-strike-premise-attack-checks) (`make fast-check`, executable-repro review, and 2-strike premise checks)
  - [SELF-EVAL-001](docs/roadmap/active-work.md#self-eval-001-build-blinded-skill-ablation-evaluation-and-recurring-mistake-structural-correction-loop) (blinded skill ablation and structural mistake correction)
  - [SUBTRACT-HYGIENE-001](docs/roadmap/active-work.md#x-subtract-hygiene-001-compact-roadmap-and-projectmd-bloat-decompose-core-monoliths-and-simplify-custody-re-traversals) (roadmap/`PROJECT.md` compaction, monolith splits, and custody simplification)
- **Existing-repository delivery & containment (`SDLC-001`, `PROJECT-LAYOUT-001`):**
  Tracked in [existing-repository delivery](docs/roadmap/existing-repository-delivery.md)
  and [ADR 0074](docs/decisions/0074-existing-repository-delivery.md) under Goals 1, 4,
  and 8 (contained `litai/` derived-project layout, worker provisioning/command
  reachability, and release measurement).
- **Retained-source scale, packaging, and native ecosystem qualification (1.5.0):**
  FreeBSD large-catalog & per-unit packaging (`RETAINED-SCALE-LIMITS-001`,
  `RETAINED-UNIT-PACKAGE-001`, `HTTP-CACHE-REFERENCE-001`), multi-target Cargo
  currentness (`CARGO-CUSTODY-PERF-001`), authored native graph qualification
  (`AUTHORED-GRAPH-QUALIFICATION-001`), and live coding-CLI child add/revision
  qualification (`QUALIFIED-CHILD-ADD-001`, `QUALIFIED-CHILD-REVISION-001`).

## Completed work

See [`CHANGELOG.md`](CHANGELOG.md) for the released, user-facing history and
[`docs/history/roadmap/`](docs/history/roadmap/completed-1.3-1.4-manifest-evidence.md)
for full archived implementation and evidence records. Key milestones tied directly to
the goals above:

- **1.4.0 / 1.5.0 landed foundation (Goals 1, 4, 5, 6):**
  - **Release-gate audit (`RELEASE-GATE-VALUE-001`, PR #539):** Inventoried framework
    gates in [`docs/development/release-gates.md`](docs/development/release-gates.md)
    and retired redundant/static blockers while keeping security, custody, and native
    acceptance intact.
  - **Continuous upstream shadow qualification (`SHADOW-001`, PR #588 / #602):**
    Delivered `litai shadow` lifecycle, sync, repair export, and reconciliation,
    verified on Linux `src/`, noneditable wheel, and multi-platform CI.
  - **JavaScript syntax admission & agent bootstrap (`JAVASCRIPT-SYNTAX-001` #536, `AGENT-BOOTSTRAP-001` #332):**
    Bound JS syntax admission to explicit grammar/package context and delivered the
    contributor bootstrap route across init, adopt, and update.
  - **Documentation & Pages reliability (`DOC-DEPENDENCIES-004`, `PAGES-DEPLOY-001`):**
    Patched documentation dependencies and separated Pages build/upload from deploy.
  - **Retained-source custody & library contracts:** Completed Cargo lexical path
    caching (`CARGO-LEXICAL-PERF-001`), retained SDK public qualification
    (`RETAINED-SDK-PUBLIC-001`), Python/JS/Rust library import isolation, Go buildable
    runtime tests (`GO-001`), and wheel/runtime Python binding (`WHEEL-PYTHON-BINDING-001`).
- **`v1.3.1` / `v1.3.0` / `v1.2.0` / `v1.1.0`:** Action-DAG scheduling and shared
  verified caches (ADR 0044), project-scoped worktrees (ADR 0046), retained-project
  Standard lifecycle (ADR 0048), repository succession (ADR 0049), forge-issue default
  tracking (ADR 0050), native Windows/macOS/Linux multi-Python qualification, and
  explicit operator adoption (`litai status`, `litai onboard`, `litai adopt`).
- **`v0.6.0` – `v0.10.0`:** Removal of host source-graph indexer, DMN/SCXML
  specification providers, Cargo lifecycle, persistent-service acceptance, executable
  cross-layer authority (ADR 0030), tuple-specific native-install SBOMs (ADR 0032),
  and prefix-installed CLI self-update (ADR 0037).
- **`v0.3.0`:** OpenCode capability preflight, graph-bound generation lock evidence,
  Go added as a first-class language Flavor, and transitive skill-dependency closure.
