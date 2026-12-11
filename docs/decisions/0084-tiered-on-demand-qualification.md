# ADR 0084: Tiered On-Demand Language and OS Qualification and Scoped Test Receipts

- Status: Accepted (2026-12-10, accepted by directing user Jordan Hubbard)
- Date: 2026-12-10
- Decision owners: directing user and literate-ai maintainers
- Release target: 1.5.0
- Roadmap: TIER-QUAL-001 in `docs/roadmap/active-work.md`
- Governance: [ADR 0006](0006-significant-feature-request-governance.md)

## Context

Empirical release-cycle analysis at `ccbdbe8eb20cb213599f8db6caf0d29ca2bddcb6`
([pstack comparison assessment](../architecture/pstack-comparison-assessment.md))
identified default multi-language and multi-OS ocean-boiling as a primary multiplicative
cost lengthening release cycles (`1.4.0` exceeded 44 days):

1. Across 368 non-merge commits in `1.4.0`, 114 commits (31.0%) address OS-specific or
   language/GPU-specific surfaces, and 25 of 82 `1.4.0` release goals (30.5%) are
   language- or OS-specific.
2. Under the current `.github/ci-matrix.json` and `scripts/select_ci_profile.py`, every
   ordinary product pull request runs 9 cross-OS and multi-language jobs regardless of
   which subsystem changed — including Ubuntu and Windows native C++ (Bazel 9.2 + Conan
   2.32), Ubuntu Elixir 1.18/OTP 27 (19.0m median, 25.1m max), and 3-OS sample
   composition — while the single `ubuntu-latest / Python 3.11` conformance job has a
   41.0m median (100.6m max) wall time.
3. Every product push to `main` executes full qualification across 24–27 jobs totaling
   ~10.34 runner-hours and 74–89 minutes wall time, including 6 Elixir/OTP x OS cells,
   5 macOS cells, 4 Windows cells, 2 C++ cells, and a FreeBSD VM.
4. `tests/conformance/support/sample_runner.py` currently rejects any project test
   receipt unless `sample_patterns == ("*",)`, coupling project and profile test
   receipts to full 32-sample catalog execution even when a project or qualification
   profile only selects a subset of languages or samples.

Recent `main` mitigations (`PR #450`, `PR #518`–`#522`, `PR #539`) trimmed peripheral
gate overhead (~15–20%) without changing the default matrix topology or receipt
coupling. Moving non-core ecosystems and non-host OS cells out of the default PR and
trunk critical path requires explicit policy boundaries so release-line attestation,
security checks, and ecosystem regressions remain fail-closed.

## Decision

Adopt a three-tier qualification architecture and explicit scoped test-receipt binding
for `1.5.0`:

1. **Partition CI and qualification into three explicit tiers:**
   - **Tier 1 (Default fast core — ordinary PRs and `main` pushes):** Runs core
     framework, CLI, contract, security, source-custody, SBOM, policy, documentation,
     and host-OS (`ubuntu-latest`) conformance checks. Splits the monolithic
     `ubuntu-latest / Python 3.11` conformance job into balanced `fast-core` and
     `slow-integration` shards with explicit per-shard timing budgets while preserving
     checkpointed runner integrity. Target: `< 15 minutes` median ordinary PR wall time
     and `>= 50%` reduction in ordinary PR and `main`-push runner-hours.
   - **Tier 2 (Path-triggered and on-demand ecosystem packs):** Ecosystem-specific
     language, build-system, GPU, and OS matrices — C++/Bazel/Conan, Elixir/Mix/OTP
     (all 6 OS x OTP cells), Rust/Cargo, JavaScript/TypeScript/Node, Go, Swift, Zig,
     CUDA, and FreeBSD (including the privileged ACL probe) — run on PRs and `main`
     pushes only when matching Flavor, skill, adapter, builder, contract, script, or
     test paths change, or when explicitly requested via `workflow_dispatch` or
     operator worker dispatch.
   - **Tier 3 (Release-line and scheduled full matrix):** Pull requests targeting
     `release/*`, pushes to `release/*`, scheduled cadence runs, and `make
     release-check` retain the complete 3-OS (`linux`, `macos`, `windows`) x
     multi-Python x full ecosystem x live-sample qualification matrix.

2. **Fail closed on path classification and shared core surfaces:**
   - `scripts/select_ci_profile.py` and `.github/ci-matrix.json` derive Tier 2 triggers
     from one declarative ecosystem-pack mapping aligned with Flavor catalog tier
     metadata.
   - Any unrecognized or shared-core path fails closed into Tier 1 fast conformance
     (never silently skipped). Any edit touching an ecosystem's Flavor, generation
     skill, adapter, contract, or tests triggers that ecosystem's full Tier 2 matrix
     (for example, any Elixir edit runs all 6 Elixir/OTP x OS cells).
   - Security, source-custody, SBOM, execution-authorization, and TCB review checks
     (`driver-review`, `runner-review`) remain mandatory in Tier 1 and Tier 3 and are
     never downgraded to optional or skipped by path scoping.

3. **Decouple scoped test receipts from mandatory wildcard `"*"`:**
   - Extend `ProjectTestReceiptPolicy` and `tests/conformance/support/sample_runner.py`
     so a project or profile test receipt records its exact `receipt_scope` (the
     selected `sample_patterns`, Flavor/language selectors, and minimum test count that
     actually executed) instead of refusing every non-`"*"` pattern.
   - Tier 3 release qualification and policies requiring full-catalog attestation
     continue to require `sample_patterns == ("*",)` and fail closed if a scoped Tier 1
     or Tier 2 receipt is presented where a Tier 3 full-matrix receipt is required.
   - Native-adopted projects ([ADR 0074](0074-existing-repository-delivery.md)) and
     targeted ecosystem runs can emit honest, content-addressed scoped receipts bound
     to the exact subset they qualified.

4. **Governance and cutover boundary (ADR 0006):**
   - Explicitly **Accepted** on `2026-12-10` by directing user Jordan Hubbard for
     `1.5.0`, authorizing the cutover of `.github/ci-matrix.json`,
     `scripts/select_ci_profile.py`, `.github/workflows/ci.yml`,
     `ProjectTestReceiptPolicy`, `ProjectTestReceipt`, and
     `tests/conformance/support/sample_runner*` receipt-scope enforcement.

## Consequences

- **Positive:** Ordinary PRs and trunk merges stop paying C++/Bazel/Conan, 6-cell
  Elixir/OTP, FreeBSD, and non-host OS runner costs when unrelated core code changes,
  unblocking the `< 15m` PR wall time and `>= 50%` runner-hour reduction targets in
  [1.5.0 velocity program](../roadmap/1.5-velocity-and-pruning.md).
- **Positive:** Scoped receipts match actual executed coordinates honestly rather than
  forcing every native or single-ecosystem run through all 32 samples.
- **Trade-off / risk:** A subtle shared-core change could break a Tier 2 ecosystem
  without tripping Tier 1; this risk is bounded by running Tier 3 on scheduled cadence
  runs and mandating full Tier 3 qualification on `release/*` lines before publication.
- **Verification obligation after acceptance:** Before closing `TIER-QUAL-001`, measure
  before/after CI wall time and runner-hours across core-only, single-ecosystem, and
  release-branch changes vetted with the 7-point benchmark checklist, and prove via
  fail-closed unit/policy tests that ecosystem edits trigger their full Tier 2 matrix,
  `release/*` refs retain Tier 3, and scoped receipts cannot satisfy full-matrix
  policies.
