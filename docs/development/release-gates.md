# Release gate inventory and disposition

This is the framework-owned inventory for [#538](https://github.com/jordanhubbard/literate-ai/issues/538)
and RELEASE-GATE-VALUE-001. It audits published default-branch source
`fb26382c4057d4b3789d7670b141c62fd3c8aae8`; it does not import an unqualified
local main or declare a new software release. The separate Aviation inventory
and removals are in [Aviation #800](https://github.com/jordanhubbard/Aviation/issues/800)
and [PR #801](https://github.com/jordanhubbard/Aviation/pull/801).

[The complete machine appendix](release-gates.json) includes all 59 current Make
targets and their commands, every step in all three published root workflows,
the baseline and candidate matrix rows, the full versioned release policy,
project-verification dispatch and 355 executable release refusal sites with source
locations. It is a static audit snapshot, not another gate or runtime registry.
Conditional, manually dispatched and artifact-publication checks are included;
counting job definitions, matrix executions and predicates as interchangeable
“gates” would inflate the totals.

## Decisions

| Existing enforcement | Decision | Evidence and resulting behavior |
| --- | --- | --- |
| Narrative hash marker / `documentation-review` | Remove from ordinary validation, initialization, reparent/update readiness, authority-identity lookup and release preflight | F08/F09 show acknowledgement churn, with no attributable narrative defect found in available history. Missing/stale state remains visible; no marker is fabricated. Explicit legacy `--record` and `--require-current` diagnostics remain opt-in. |
| `format-check` and direct CI/Windows `ruff format --check` | Remove as validation, CI and release blockers | No attributable product catch. Formatting remains an authoring command; strict `ruff check` stays. |
| `skills-check`, changed-skill admission matrix row and root skill prerequisite | Remove as mandatory admission | No attributable product catch by that aggregate evaluator. Its third-party schema/PII/license/quality/unicode/lint report is also retired as a requirement; retained catalog/schema/parity/security tests do not pretend to reproduce the same report. Optional evaluator commands remain developer diagnostics. |
| Second `driver-review` entry in the ordered release ladder | Remove duplicate execution | Release preflight already checks the same pin. Keep that preflight and lifecycle identity guards. F01 demonstrates actual authority-drift detection. |

The ordered release ladder falls from **15 to 12 gates**. Its preflight retains
both driver and runner identities. CI retains all three workflow definitions and
seven job definitions; the dynamic matrix falls from **26 to 25 declared rows**
by removing changed-skill admission. PR, full and scoped profiles select different
subsets; these counts are not the number of jobs in every run. All remaining
matrix rows and their selection policy are preserved.

## Retained release ladder

`make release-check` checks the driver and runner pins before invoking its runner.
The following twelve ordered gates remain. “Unknown” means historical attribution
is absent or insufficient; it is not an invented zero or a measured effectiveness
claim. Counts refer to distinct defects only where the original record supports it.

| Gate | Boundary / historical finding |
| --- | --- |
| `repository-layout-check` | Contained tracked source/layout, generated-output and host-path policy. No uniquely attributable historical product catch established. |
| `public-export-check` | Actual public export usability. F05 documents an escaped export defect when this gate was omitted; it is not credited as a catch. |
| `python-check` | Actual discovered framework tests, compile checks and host-path policy; F02 template parity, F10 CLI-reference omission. Keeps security, refusal and source-currentness coverage. |
| `lint` | Static correctness, imports and names; distinct from retired formatting. Historical first-catch attribution unknown. |
| `openspec-check` | Deterministic specification validity, retained as structural input validation. Product-bug attribution unknown. |
| `documentation-check` | Actual dependency/roadmap references and rendered documentation. F07 supports real link checking; F13 is this audit’s actual catch of two high dependency advisories by `dependencies:check`. Counts are advisories, not demonstrated application exploits. |
| `installed-e2e` | Installed CLI/command-worker sentinel boundary, not the live sample journey. Historical unique-catch attribution unknown. |
| `wheel-check` | Noneditable wheel outside the checkout, packaged bytes and installed journeys. F04 records an interpreter-selection fixture failure, not a fabricated runtime bug. |
| `install-check` | Isolated tool-bootstrap installation journey. Different from the live installed-project journey. Historical unique-catch attribution unknown. |
| `installed-project-e2e` | Explicitly live installed-project journey. F06 supports actual generated and packaged execution; its original exact automated job attribution is unknown. |
| `samples` | Authorized native sample matrix; real toolchain/compiler/provider behavior cannot be inferred from mocks. F06 and still-open F11 illustrate the boundary. |
| `test-receipt-current` | Current local Git assertion bound to authority, suite and runner identities. It is not remote attestation or proof that unperformed tests passed. |

The appendix retains every other developer Make entry point, including opt-in
provider resolution, source admission, remote evidence, inherited sessions,
target matrices, native toolchains, packages, host round trips and platform sample
regression. They qualify their selected claims; listing them does not require
running all live providers or every platform for an unrelated change.

## CI and platform coverage

| Workflow / job | Role and disposition |
| --- | --- |
| Framework CI / `profile` | Select exact change scope and matrix. Retain; fail-closed selection has its own tests. |
| Framework CI / `freebsd-posix-acl` | Scoped privileged native POSIX ACL proof. Retain; Linux/macOS emulation does not replace native filesystem behavior. |
| Framework CI / `checks` | Dynamic rows for labs, documentation, CI policy, qualification fixtures, native sample composition, Linux conformance, Windows gates/shards, native C++, Elixir/OTP and PR platform smoke. Only external skill admission is removed. All row commands/conditions are enumerated in JSON. |
| Framework CI / `macos-qualification` | Full native qualification (four Python 3.11 partitions and one Python 3.14 smoke cell). Retain. PR smoke is explicitly not full release qualification. |
| Conference Pages / `build` and `publish` | Build/check site then upload/deploy with separated permissions and retry boundaries. F07 demonstrates broken-link detection. Keep; site publication is also a deliverable, not a claimed runtime-bug detector. |
| Native SDK qualification / `public-sdk` | Manually selected candidate on native FreeBSD 15.1 amd64, retained separately from ordinary CI. Keep actual native admission and failed evidence. |

The forge lists additional workflow records for coverage-pilot and native Windows
ARM64 work on other references. Their files are absent from this published
baseline; they are classified separately rather than imported from local main.
Branch-protection REST returned 404 and the ruleset list was empty. This does not
remove the repository's review and qualification policy or claim a protected
merge where no server rule exists.

## Other admission and delivery boundaries

These are inventoried separately from bug detectors. A release tag, configured
artifact, authorization boundary or promised deliverable does not become optional
because no prior attempted violation was recorded.

| Boundary | Required scope and disposition |
| --- | --- |
| Independent source review / PR landing | One consolidated review of a stable candidate; reuse exact valid evidence. Preserve findings and required CI. |
| Clean prepared source / versioning | Exact clean commit, semantic version transitions and mirrors, release branch and immutable tag membership. Preserve collision refusals. |
| Contributions / roadmap | Current included work and owner-approved dispositions; do not erase unfinished goals to obtain a green release. |
| Three-OS release policy | Linux, macOS and Windows action cells remain. Windows native runner retains lint, OpenSpec, wheel and tests, without formatter blockers. Policy CI is currently optional; that does not waive the separate development landing matrix. |
| Artifact gate | Actual `make release-artifacts` output and manifest, with wheel, Codex plugin and Claude plugin roles. Different packages are not duplicates because they share source. |
| Documentation / collateral delivery | Actual current documentation and the required minor/major document-pair artifacts and publication receipts remain promised deliverables under PROJECT Goal 1. Narrative marker state is advisory. No remote publication is authorized by this audit. |
| Driver / runner TCB | Current reviewed executable closure; F01 found drift. Recording a new pin requires reviewing that change, not skipping a failure. |
| Project verify | Structural authority, exact locks, source intelligence where selected, and declared HTML/tree/other project checks remain. All dispatch functions are enumerated. |
| Generation / provider / host execution | Preserve explicit execution/egress authorization, source admission, budgets and provider boundaries. Mocked proof does not admit actual generated code. |
| Dependencies / interfaces / native consumers | Current locks, SBOMs, capability interfaces, ABI/target, native compiler execution and relocated real consumers. Native SDK #48 and #452 remain separate unfinished work. |
| Source custody / security | Containment, ACLs, credentials, symlink/path validation, complete membership, byte identities and closing currentness checks remain. No security test is waived. |
| Evidence / receipts | Exact source, suite, runner and artifact bindings, actual discovered case accounting and truthful failure/skip records remain. No synthetic success or marker self-attestation. |
| Resume / retries | Mutable checkpoint progress is diagnostic, not sealed release evidence. Retain clean-success requirements where no independently valid reusable receipt exists. Retry only invalidated or failed scope; preserve setup failures distinctly. |
| Published read-back | Verify the actual selected tag, assets and current release metadata. An accepted upload request alone is not delivery. |
| Setup / concurrency / retention | Tool prerequisites, timeouts, job serialization and retained failure artifacts are operational controls, not extra bug-finding credits. |

## Historical measurement and limits

The available current-repository capture contains **217 issues / 890 comments**
and **321 PRs / 508 comments / 6 reviews / 0 inline comments**, without pagination
truncation. Fourteen curated records in the appendix distinguish product defects,
authority drift, escaped defects, fixture errors, acknowledgement churn and open
qualification. No claim is made that deleted logs or pre-migration history was
reconstructed. Regression tests added with a fix are not automatically credited
with discovering that fix. Twenty-three failures caused by one Windows custody
assumption are counted as one demonstrated defect, not twenty-three.

Unknown first-catch history remains explicit for retained validity, security and
delivery boundaries. The retired detectors have no attributable product catch in
the available records and insufficient justification as universal release
blockers. This audit does not establish that every remaining check has measured
historical bug-finding value or that every release obligation is complete.

Focused evidence preserves the original stale/missing-marker refusal, proves
normal validation accepts advisory markers while rejecting a malformed manifest,
and uses real Make prerequisite tripwires to prove retired gates are not invoked
while driver/runner failures still stop execution. Broader exact-candidate CI,
security regression, source review and resulting-main admission remain required
before this work is recorded complete in the owning queue.

The first full candidate matrix also exposed F14: two obsolete test expectations
for the retired marker. Focused corrections preserve authored delegates, source
custody and non-admission of execution, and retain a real broken-reference
refusal. Their original failures and the first malformed-manifest test’s
status-code mismatch are retained separately. Local browser checks initially
could not import uninstalled KaTeX/Mermaid dependencies; that is setup failure,
not product behavior or passing documentation qualification. Required installed
rendered-document checks remain pending normal CI.
