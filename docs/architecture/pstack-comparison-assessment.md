# pstack vs. Literate AI: intent, design, and empirical release-cycle assessment

This assessment compares [cursor/plugins `pstack`](https://github.com/cursor/plugins/tree/faa9c56d0f8034ef75948c7f0dc411ff2d950251/pstack)
against Literate AI to separate shared SDLC values from architectural differences,
empirically test why Literate AI release cycles have lengthened over time, evaluate
the impact of recent `main`-branch mitigations, and identify concrete `pstack`
practices worth adopting in `1.5.0` under [VELOCITY-001](../roadmap/active-work.md#x-velocity-001-bound-release-cycles-through-tiered-on-demand-qualification-upstream-pruning-and-subtraction-hygiene).

## Reviewed baselines and reproduction scope

Measured on 2026-12-08 from exact Git checkouts (no upstream `pstack` code is
vendored into this repository):

- **`cursor/plugins` (`pstack/`):** commit `faa9c56d0f8034ef75948c7f0dc411ff2d950251`
  (`plugin.json` version `0.15.51`, MIT license): 643 files total (160 Markdown
  files / 7,261 lines across 60 skills, 24 principles, 22 playbooks, and a 10-page
  guide; 81 TypeScript files / 21,953 lines concentrated in `watch-pr` and
  `statechart`; remaining files are TLA+/Lean test corpora and guide images).
- **`literate-ai` (`main`):** commit `ccbdbe8eb20cb213599f8db6caf0d29ca2bddcb6`
  (`1.4.0` development): 5,385 tracked files (`src/` 984 Python files / 408,737 LOC;
  `tests/` 868 Python files / 219,448 LOC with 2,966 `def test_*` functions;
  `docs/` 348 files / 112,577 lines; `skills/` 88 canonical `SKILL.md` files;
  `flavors/` 41 Flavors; `docs/decisions/` 67 ADRs; `docs/roadmap/active-work.md`
  2,065,766 bytes / 24,191 lines; `PROJECT.md` 69.4 KB / 985 lines).

## Intent and design comparison

External comparisons often group `pstack` and Literate AI as parallel SDLC efforts.
They share core engineering values — anti-slop discipline, evidence over self-report,
independent verification, and encoding recurring rules in executable tooling rather
than prose — but they optimize **opposite layers** of the software lifecycle.

| Dimension | `pstack` (`0.15.51`) | Literate AI (`1.4.0` dev) |
| --- | --- | --- |
| Primary thesis | *"If you want to go fast, go deep first."* Best spec is code; turn an interactive or cloud coding agent into a high-signal engineer on existing source. | Provider-neutral, cryptographically verifiable release-engineering and SDLC harness; specs/locks/SBOMs/receipts form an unbroken, independently verifiable evidence chain. |
| Center of gravity | **Upstream judgment and early pruning** (design shape, prototypes, multi-model arena/interrogate, slop/comment stripping, PR-scoped verification). | **Downstream custodial attestation** (SHA-256 content pins, CycloneDX SBOMs, isolated build/acceptance oracles, multi-repo inheritance DAG, SemVer release governance). |
| Verification model | One project-local verify skill (`Launch`/`Doctor`/`Drive`/`Evidence`/`Cleanup` + feature map) and targeted TLA+/Lean formal checks for the repo's actual stack. | 41 cataloged Flavors across 9 languages, 6 build systems, 4 OSes, and 9 packagers; 12-gate ordered release ladder; 25-row GitHub CI matrix; 32 sample components. |
| Self-evaluation and error pruning | Explicit upstream pruning loops: `/interrogate` (only executable repros survive), `/arena` (cross-vendor judge + graft), `/correct` (architecture -> types/lint -> tests -> docs), `/no-prose` (blinded 3-arm ablation), `Attack the Premise` (2-strike tripwire). | Strong post-build/post-test failure refusal, but narrow pre-build pruning: `FilesystemStandardCandidateRepairAdapter` matches 5 hardcoded error regexes after build/test failure; no blinded behavioral skill eval; `staging`/`production` review is non-executable prose. |
| Delivery unit and release bounding | Small, independent, trunk-based PRs; `git patch-id` + build-equivalence verdict reuse across rebases; block only on PR-introduced regressions; cap rebase churn. | Versioned SemVer releases with an immutable release-goal manifest (`release-goals.json`) that blocks publication until every included goal closes or receives explicit user-approved deferral. |
| Portability and supply-chain authority | Tightly coupled to Cursor (and Claude Code adapter); no SBOM, content-addressable receipt chain, multi-repo inheritance DAG, or SemVer publication read-back. | Provider-neutral CLI (`codex`, `claude`, `cursor-agent`, `opencode`, `pi`); deterministic CAS receipts, SBOMs, security scanning, explicit execution authorization, and publication verification. |

**Conclusion:** `pstack` is not a replacement for Literate AI's custodial, supply-chain,
and provider-neutral release core. Conversely, Literate AI's downstream attestation
machinery does not substitute for `pstack`'s upstream pruning, blinded self-evaluation,
subtraction discipline, and delivery-scope bounding. The two stacks are complementary.

## Empirical analysis: why Literate AI release cycles keep lengthening

### Measured release-cycle trajectory

From `git tag`, `git rev-list`, and `CHANGELOG.md`:

| Release | Date | Cycle days | Non-merge commits (`mb..ref`) | `src/` `.py` files | `tests/` `.py` files | ADRs | `active-work.md` | `PROJECT.md` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `v0.6.0`–`v1.0.1` | 2026-08-25 to 2026-09-10 | 1–8 d | — | — | — | — | — | — |
| `v1.1.0` | 2026-10-04 | 24 d | — | 723 | 574 | 49 | 1,887 KB | 40.8 KB |
| `v1.2.0` | 2026-10-11 | 7 d *(2 large deferrals)* | 138 | 794 | 695 | 50 | 1,997 KB | 42.5 KB |
| `v1.3.0` | 2026-10-25 | 14 d | 306 | 860 | 777 | 51 | 2,319 KB | 51.5 KB |
| `v1.3.1` | 2026-10-29 | 4 d *(8 deferrals + Win waiver)* | 69 | 862 | 782 | 51 | 2,362 KB | 51.5 KB |
| `1.4.0` (in progress) | 2026-10-25 to 2026-12-08+ | **44+ d (open)** | **368** (141 PR merges) | **984** | **868** | **67** | **2,019 KB** | **69.4 KB** |

Every fast post-1.0 cut (`v1.2.0` at 7 days, `v1.3.1` at 4 days) achieved bounded cycle
time **only** by explicitly deferring major obligations or waiving Windows qualification.
Without explicit scope bounds, `1.4.0` has already reached 44+ days with **43 of 82**
mandatory release goals in `docs/roadmap/release-goals.json` still unchecked, **120 open
GitHub issues** (17 on `1.4.0`, 98 already queued on `1.5.0`, 5 untargeted), and
**57 open pull requests** (47 draft).

### Root-cause evaluation (hypotheses tested against repository evidence)

Four interacting structural drivers explain the observed growth — validating the
"ocean-boiling" hypothesis as a major multiplicative cost while showing three
co-equal causes that ocean-boiling alone does not explain:

1. **Proven — Default multi-language and multi-OS ocean-boiling (multiplicative tax):**
   - **Commit and goal share:** Across 368 non-merge commits in `1.4.0` (`merge-base(v1.3.0, HEAD)..HEAD`),
     **114 commits (31.0%)** address OS-specific (51 commits / 13.9%: Windows 8.2%,
     FreeBSD 5.2%, macOS 1.1%) or language/GPU-specific work (77 commits / 20.9%:
     Python/wheel 8.4%, Rust/Cargo 5.2%, JS/Node 2.7%, Go 2.4%, C++/Bazel/Conan 2.2%,
     CUDA 0.8%). Across `1.4.0`'s 82 release goals, **25 goals (30.5%)** are language-
     or OS-specific.
   - **Always-on CI amplification:** Per `.github/ci-matrix.json` and
     `scripts/select_ci_profile.py`, every ordinary product PR runs **9 cross-OS /
     multi-language jobs** regardless of which subsystem changed — including Ubuntu and
     Windows native C++ (Bazel 9.2 + Conan 2.32), Ubuntu Elixir 1.18/OTP 27 (median 19.0m,
     max 25.1m), and 3-OS sample composition. Every product push to `main` triggers full
     qualification across **24–27 jobs totaling ~10.34 runner-hours and 74–89 minutes wall
     time**, including **6 Elixir/OTP x OS cells (18.9–31.3m each)**, **5 macOS cells
     (up to 68.8m)**, **4 Windows cells (20.5–51.4m each)**, **2 C++ cells**, and a
     **FreeBSD VM**.
   - **Receipt coupling:** `tests/conformance/support/sample_runner.py` rejects project
     test receipts unless `sample_patterns == ("*",)`, forcing full-catalog execution
     rather than scoped qualification.

2. **Proven — Unbounded monolithic release-scope ratchet (runaway feedback loop):**
   - `1.4.0` began with 8 goals deferred from `1.3.1`, then `RELEASE-INTEGRATION-005`
     swept 51 open issues, 4 PRs, newly filed October–November issues, and 16 new ADRs
     (`0052`–`0074`) into a single blocking manifest of **82 mandatory goals**.
   - Because `release-goals.json` blocks publication until every included goal closes
     (requiring explicit user-approved deferral JSON to move any item), longer releases
     accumulate more mid-flight issues, which get absorbed into the same release,
     creating a positive feedback loop.
   - `RELEASE-COLLATERAL-001` further couples major/minor code publication to full
     documentation, slide-deck, and media regeneration.

3. **Proven — Late defect discovery and weak upstream pruning (rework and CI latency):**
   - **30.2% of `1.4.0` commits (111/368)** are fix/repair/rework commits.
   - Across the last 40 `CI` workflow runs, **16 failed (40.0%)**, 7 were cancelled,
     and 17 succeeded. In the last 15 runs, `ubuntu-latest / Python 3.11` failed **7 times**
     with a **41.0m median (100.6m max)** wall time — meaning routine regressions are
     discovered 30–54 minutes downstream rather than in under 2 minutes locally.
   - In generation, `FilesystemStandardCandidateRepairAdapter` only matches 5 hardcoded
     regex patterns after full build/test rejection, and `workflows/production/` has no
     executable adversarial check or 2-strike `Attack the Premise` stop rule.

4. **Proven — Self-referential custody complexity and zero subtraction pressure:**
   - **21.5% of `1.4.0` commits (79/368)**, **28.0% of `1.4.0` goals (23/82)**, and
     **21.3% of all tests (632/2,966)** belong to retained-tree custody, currentness
     revalidation, SDK/SBOM/ACL/symlink edge cases, and verification-harness repairs.
   - Core modules have grown into multi-thousand-line monoliths: `sample_runner.py`
     (9,846 LOC), `standard_local.py` (8,704 LOC), `observation.py` (5,451 LOC),
     `project_releases.py` (5,370 LOC), and `coding_cli.py` (5,120 LOC).
   - Roadmap and governance files accrete without compaction: `docs/roadmap/active-work.md`
     is **2.07 MB / 24,191 lines / 660 items**, of which **421 items (505.8 KB) are
     already `[x]` complete** and **96 unchecked items still carry stale `1.1.0` targets**.
     `PROJECT.md` has grown 70% since `v1.1.0` (40.8 KB -> 69.4 KB / 985 lines).

### Evaluation of recent `main`-branch mitigations

Recent `main` landings (`PR #450`, `PR #518`–`#522`, `PR #539` / `RELEASE-GATE-VALUE-001`)
made real, disciplined progress:

- Removed 3 unproductive blockers (`documentation-review` narrative marker,
  `format-check`, mandatory `SkillEvaluator`) and 1 duplicate `driver-review`
  (release ladder 15 -> 12 gates; CI matrix 26 -> 25 rows).
- Dropped duplicate `platform-smoke` from full qualification (`PR #520`), added
  critical-path timing (`PR #519`), shared one exact wheel across install gates
  (`PR #450`), and landed minimal `litai/` native adoption bootstrap (`PR #518`).

**Why they have not yet proven shorter release cycles:** Even immediately after
`PR #539`, its own resulting-main CI run still executed **24 jobs in 73.8 minutes**
(and `PR #539` itself consumed 3.65 hours of CI wall time across 4 runs), while
`1.4.0` remains open with 43 unchecked blocking goals. Those mitigations trimmed
peripheral ceremony (~15–20% of gate overhead) without changing the four structural
drivers above.

## What Literate AI should adopt from `pstack` (and what to reject)

| `pstack` mechanism | Value for Literate AI | Adoption decision for `1.5.0` | Owning `1.5.0` item |
| --- | --- | --- | --- |
| Project-scoped verification + zero global language matrix (`create-verification-skill`) | Matches native-first delivery (`ADR 0074`): qualify only the ecosystems a project or PR actually touches; move non-core languages/OSes to on-demand tiered qualification. | **Adopt (with fail-closed release-line matrix).** Never silently drop security or release-line attestation; move ecosystem cells out of the default PR/trunk critical path. | `TIER-QUAL-001` |
| Small verifiable units, `git patch-id` verdict reuse, and non-regression PR blocking (`shipping.md`, `autopilot-full.md`) | Breaks the monolithic release-scope ratchet and eliminates redundant re-qualification across clean rebases. | **Adopt.** Add release-train WIP/freeze bounds, explicit deferral defaults for mid-cycle arrivals, and cryptographic `patch-id` + artifact-digest lane reuse. | `RELEASE-SCOPE-001` |
| Executable adversarial review (`/interrogate`), slop stripping, and 2-strike `Attack the Premise` tripwire | Prunes bad code generation and PR regressions before 41–100m CI or multi-round repair loops. | **Adopt.** Add `< 2 min` local pre-push gate, executable-repro interrogation skill, richer pre-build candidate pruning, 2-strike repair tripwire, and native verify-skill generator. | `EARLY-PRUNE-001` |
| Blinded skill ablation (`playbooks/eval.md`, `/no-prose`) and history-mined structural fixes (`/correct`) | Replaces retired static `SkillEvaluator` with real behavioral proof and enforces Architecture -> Types/Lint -> Tests -> Prose ordering. | **Adopt.** Implement provider-neutral blinded skill eval (fulfilling `SDLC-001`'s behavioral comparison), `/correct`-style recurrence miner, and prose ablation audit. | `SELF-EVAL-001` |
| `Subtract Before You Add` and `/benchmark-checklist` | Reverses unbounded code, roadmap, and custody accretion and prevents unvetted perf claims. | **Adopt.** Compact `active-work.md` and `PROJECT.md`, decompose the 3 largest monoliths, simplify redundant custody re-traversals, and enforce 7-point benchmark vetting. | `SUBTRACT-HYGIENE-001` |
| *"No planning / best spec is code"*, Cursor-only custom modes, `/loop` overnight merge without SemVer/SBOM custody | Conflicts with Literate AI's provider-neutral authority, supply-chain SBOMs, explicit execution authorization, and SemVer release custody. | **Reject.** Preserve Literate AI's deterministic authority core, provider neutrality, and fail-closed security/release gates. | — |
