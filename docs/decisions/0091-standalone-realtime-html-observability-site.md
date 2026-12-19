# ADR 0091: Standalone Real-Time HTML Observability Web Application in `_build/index.html`

- Status: Accepted
- Date: 2026-12-19
- Accepted: 2026-12-19 (explicit directing-user acceptance by Jordan Hubbard via accept-as-proposed)
- Decision owners: directing user (Jordan Hubbard) and literate-ai maintainers
- Release target: 1.5.4 (backportable to `release/1.5.x` from `main`)
- Roadmap: pending explicit acceptance (will allocate `OBSERVE-SITE-001` via `litai work record`)
- Governance: [ADR 0006](0006-significant-feature-request-governance.md)
- Related: [ADR 0058](0058-hierarchical-retained-tree-information-cards.md), [ADR 0089](0089-longitudinal-sdlc-performance-telemetry.md), [ADR 0090](0090-tracked-skill-mixins.md)

## Context

Literate AI already produces rich, structured observability data across multiple planes:

- **Authority & composition graph:** Components, Flavors, Skills (agent,
  `specification-to-source`, `source-to-specification`), MCPs, Workflows, Routing rules,
  repository parents/lineage, and — as of `1.5.3` (ADR 0090) — **tracked skill mixins**
  (`mixin-provides` and `shadowed-by` edges).
- **Code & module structure:** Source trees, language modules, import/dependency chains
  (`DependencyChainImpactAnalyzer`), retained-tree directory and unit cards (ADR 0058),
  and source-intelligence metadata.
- **Build & test cached state:** `TestPinCache` hits/misses/digests (`test_impact.py`),
  component lock health (`project_lock_health.py`), verification gate verdicts
  (`project_verification.py`), and active/historical run steps and receipts in
  `evidence_ledger.py` (`OBJ_DIR/evidence/`).
- **Performance & release-build telemetry:** Structured command/worker spans in `perf.py`,
  timing summaries in `evidence_timing.py`, and longitudinal SDLC performance attribution
  (ADR 0089).

Today, however, turning a repository into an immediately browsable visual cockpit falls
short in five concrete ways:

1. **No zero-friction `_build/index.html` entry point.** `litai render html` renders one
   isolated surface file at a time, and `litai render dashboard` composes only
   pre-declared, already-rendered `html_render_requests` via `<iframe>` panes. Opening
   `_build/` in a browser does not work out of the box as a standalone web application.
2. **Incomplete object coverage and siloed views.** Existing HTML surfaces omit tracked
   skill mixins (`html_staleness.py` does not even track `.literate/skill-mixins.json`),
   source/code modules and their test-impact blast radius, `TestPinCache` hit/miss state,
   live `evidence_ledger.py` run progress, and release-build bottleneck diagnostics.
3. **No real-time updates while operations run.** Existing HTML files are point-in-time
   snapshots. When builds, test runs, updates, or releases are actively running in the
   repository, operators cannot keep `_build/index.html` open to watch objects, caches,
   runs, and performance spans mutate live.
4. **Offline `file://` limitations.** The interactive DAG view requires an external CDN
   (`pinned-cdn` Cytoscape) and degrades to a plain list when offline; standard `fetch()`
   polling fails under browser `file://` CORS restrictions.
5. **Editable-checkout friction.** `observe_html_framework()` refuses editable installs
   (`pip install -e .`), which is right for committed release-gated HTML provenance but
   blocks contributors from inspecting their own local `_build/` site during development.

Operators need it to be effortless to **open `file://.../_build/index.html` in any web
browser** and immediately treat a Literate AI project's build directory as a standalone,
real-time, filterable, multi-view web application showing every artifact in the project
and every change as it happens.

## Decision

Introduce a **standalone, real-time HTML observability web application** rooted at
`<OBJ_DIR>/index.html` (default `_build/index.html`), driven by a unified all-object
observability model, zero-server `file://` live updates, controllable filters and view
types, continuous release-build performance diagnostics, and an upgraded super
`render-html-observability` skill.

### 1. Clean separation: live `_build/` web app vs. committed HTML artifacts

Preserve the existing committed-artifact contract (`litai render html`,
`html_render_requests`, `litai verify --gate html-observability`, strict wheel-only
provenance) untouched for deterministic, committed repository HTML files.

Alongside it, establish `<OBJ_DIR>/index.html` (and `<OBJ_DIR>/site/`) as a **disposable,
derived, real-time observability site**:

- **Works in both installed wheels and editable checkouts.** Every site manifest records
  honest provenance (`"installed-wheel"` with full wheel digest vs. `"editable-dev"` with
  checkout commit/dirty status) and clearly displays its provenance badge in the UI. It
  never impersonates a release-attested committed artifact.
- **100% self-contained over `file://`.** Zero local HTTP server required, zero external
  CDN dependency, zero `fetch()` calls blocked by `file://` origin policy. Everything —
  HTML, CSS, interactive graph/chart/tree rendering JS, and data shards — lives under
  `<OBJ_DIR>/index.html` and `<OBJ_DIR>/site/`.
- **Safe filesystem custody.** Uses `_filesystem` / `cache_directories.py` containment
  checks (rejecting symlink/reparse escapes) and temp-file + atomic `os.replace` writes so
  concurrent browser reads never see partial or corrupted files.

### 2. Unified All-Object Observability Model (`site/data/*.js`)

Split site state into bounded, independently-updatable channels under `<OBJ_DIR>/site/data/`,
each carrying a schema URN, channel digest, monotonic sequence number, and UTC timestamp:

| Channel file | Domain / Objects covered | Primary existing owners |
| --- | --- | --- |
| `state.js` | Lightweight site manifest (`~1–2 KB`): project identity, git branch/HEAD/dirty status, provenance mode, active running operations, per-channel `(seq, digest, updated_at, count)` index for cheap polling. | `projects.py`, `version.py`, `evidence_ledger.py` |
| `authority.js` | Complete authority graph: Project, Parents/Lineage, **Components**, **Flavors**, **Skills** (agent, spec-to-source, source-to-spec), **Tracked Skill Mixins** (ADR 0090: kind, URL, rev, commit, files, `mixin-provides`, `shadowed-by` overrides), **MCPs**, **Workflows**, **Routing**, **Docs/ADRs**, plus bounded verified source excerpts. | `project_authority_graph.py`, `contracts/skill_mixins.py`, `html_source_excerpts.py` |
| `modules.js` | Code & module inventory: source tree hierarchy, detected language modules (Python/Rust/TS/JS/C++/Elixir/etc.), import/dependency graph edges, test-module mapping, blast-radius fanout metrics, and ADR 0058 retained-tree links when present. | `test_impact.py` (`DependencyChainImpactAnalyzer`), `source_intelligence.py`, `html_tree_freshness.py` |
| `cache.js` | Build & test cache state: `TestPinCache` entries (test module, pin digest, last pass/hit/miss status, cache hit rate, corruption flag), component lock health (`observe_project_locks`), verification gate verdicts (`observe_project_verification`), and build/package artifacts in `_build/`. | `test_impact.py`, `project_lock_health.py`, `project_verification.py`, `cache_directories.py` |
| `runs.js` | Active and historical build, test, qualification, and release runs from `evidence_ledger.py`: hierarchical node tree, per-step state (`pending`/`running`/`passed`/`failed`/`skipped`), elapsed time, command summary, and reduced error excerpts. | `evidence_ledger.py`, `evidence_timing.py` |
| `perf.js` | Performance telemetry & **continuous release-build assessment**: recent `PerformanceSpan` records, ADR 0089 project-keyed longitudinal trends & attribution buckets (control-plane vs. toolchain vs. worker/CI), shard balance & queue-vs-run breakdowns, pin-cache efficiency, and ranked bottleneck findings. | `perf.py`, `evidence_timing.py`, ADR 0089 ledger, release timing snapshots |
| `events.js` | Bounded rolling ring-buffer (e.g., last 500 events) of real-time repository mutations: CLI command start/finish, step state transitions, cache writes/invalidations, mixin updates, and file/artifact refreshes. | CLI dispatch, `perf.py`, `evidence_ledger.py`, `test_impact.py` |

### 3. Zero-Server Real-Time Updates over `file://`

Browsers block `fetch()` / `XMLHttpRequest` across local files on `file://`, but allow
dynamically loading local `<script>` elements with relative paths:

1. Each data file in `<OBJ_DIR>/site/data/<channel>.js` is a valid JS module-free envelope:
   ```js
   window.__LITAI_SITE_PUSH__("state", { /* canonical JSON payload */ });
   ```
   All embedded JSON escapes `<`, `>`, `&`, `\u2028`, `\u2029` identically to
   `html_emitter._json_script`. No user/source strings are ever interpolated as HTML; the
   UI renders untrusted text strictly through `textContent` / DOM builders.
2. `_build/index.html` loads `site/data/state.js` and all initial channels on open, then
   runs a controllable **Live Watch** loop (toggleable: `Live (1s / 2s / 5s)` or `Paused`):
   - Each tick appends a cache-busted `<script src="site/data/state.js?t=...">`, removes
     the previous script node on load/error, and compares each channel's `(seq, digest)`.
   - Only channels whose digest changed are reloaded via dynamic `<script>`.
   - Active view state (pan/zoom, selected node, active filters, expanded tree folders,
     search query) is preserved across live updates, while changed objects pulse briefly
     and appear in the **Live Activity** stream.
3. **Incremental, fail-soft mutation hooks during `litai` operations:**
   - Top-level `litai` commands (`cli/dispatch.py`), `evidence_ledger.py` step transitions,
     `PerformanceRecorder` flushes (`perf.py`), `TestPinCache.save()` (`test_impact.py`),
     and `skills mixin` / `update` / `verify` / `release` emit targeted channel updates
     (e.g., `events.js` + `state.js` on start, `runs.js`/`perf.js`/`cache.js` as steps
     progress) using atomic `os.replace`.
   - Updating `state.js` + `events.js` is bounded to **< 10 ms** and is strictly fail-soft:
     any filesystem error or read-only `OBJ_DIR` is silently ignored and never fails the
     primary operation.
   - Controlled via `LITAI_LIVE_SITE` (`auto` default when `<OBJ_DIR>/index.html` exists
     or on explicit `litai render site`; `1` to auto-bootstrap on any operation; `0` to
     disable live mutations in latency-sensitive inner loops or tests).

### 4. Controllable Filters and Multiple View Types

Every view operates over one shared, reactive **Filter State** (synchronized to the URL
`#hash` so filtered views are bookmarkable and reload-safe):

- **Controllable Filters:**
  - **Object kinds** (multi-select chips with live counts): `project`, `parent`,
    `component`, `flavor`, `skill`, `mixin`, `mcp`, `workflow`, `routing`, `doc`,
    `module`, `test`, `cache`, `run`, `perf-span`.
  - **Edge kinds** (multi-select toggles): `mixin-provides`, `shadowed-by`,
    `flavor-selection`, `component-dependency`, `module-import`, `test-covers`,
    `repository-parent`, `workflow-route`.
  - **Status / Health:** `all`, `ok / pass / hit`, `stale / miss`, `running / active`,
    `failed / conflict`, `shadowed / overridden`, `changed-recently`.
  - **Scope / Layer:** Authority, Mixins, Code/Modules, Build & Test Cache, Performance,
    or specific Component/directory prefix.
  - **Search:** Instant substring/regex filter over IDs, paths, labels, properties, and
    error codes.
- **View Types** (top-level view switcher):
  1. **Overview** — Project posture banner, live running-operation indicator, KPI summary
     cards (authority objects, mixins, modules, test pin-cache hit rate, latest gate &
     run status, top release bottleneck), and recent real-time mutations.
  2. **Graph** — Self-contained interactive Canvas/SVG graph renderer (zero CDN) with
     selectable layout modes (**Layered DAG**, **Clustered by Plane**, **Force-Directed**,
     **Radial Neighborhood**), zoom/pan/fit/focus, edge-type styling (distinct visual
     treatment for horizontal `mixin-provides` & `shadowed-by` vs. vertical inheritance),
     and click-to-inspect side drawer.
  3. **Modules & Tree** — Hierarchical repository/code-module explorer showing every
     authority file, mixin file, source module, and test module, with import fan-in/fan-out
     blast-radius badges (highlighting barrel files that trigger wide test invalidation)
     and bounded source preview.
  4. **Build & Test Cache** — `TestPinCache` hit/miss explorer, impacted vs. cached test
     breakdown, live/historical `evidence_ledger.py` run tree with step timings & errors,
     component lock health, and verification gate matrix.
  5. **Performance & Bottlenecks** — Live span waterfall/timeline, stage duration
     histograms, attribution breakdown (control-plane vs. toolchain vs. worker/CI),
     release-build queue vs. execution chart, shard-imbalance detector, and continuous
     ranked optimization recommendations.
  6. **Live Activity** — Real-time chronological stream of mutations as `litai` operations
     run, with diff badges (`added`, `updated`, `invalidated`, `started`, `passed`,
     `failed`) and click-through to the affected object.
  7. **Catalog Table** — High-density sortable table of all filtered objects with CSV/JSON
     export and full provenance/property/source inspector drawer.

### 5. CLI Surface, `Makefile` Integration, and Super HTML Observability Skill

- **CLI:** Add `litai render site` (`--project .`, `--output <OBJ_DIR>/index.html`,
  `--include-modules/--no-modules`, `--watch` optional background refresher, `--open`
  optional browser opener) alongside existing `litai render html` and
  `litai render dashboard`.
- **Staleness fix:** Add `.literate/skill-mixins.json` to `html_staleness.py`'s
  `_OPTIONAL_METADATA_FILES` so committed `authority-graph` HTML artifacts also properly
  detect mixin changes as stale.
- **Super HTML Observability Skill:** Upgrade `skills/agent/render-html-observability/SKILL.md`
  (and `src/literate_ai/project_template/skills/agent/render-html-observability/SKILL.md`)
  into the complete agent & operator authority covering:
  - Building and opening `<OBJ_DIR>/index.html` as a standalone real-time site;
  - Inspecting every object plane (authority, mixins, code modules, build/test caches,
    live runs, and performance/release bottlenecks);
  - Using controllable filters and view types to diagnose blast-radius fanout, cache
    misses, mixin overrides, and build/release regressions;
  - Maintaining strict separation between the live `_build/` site and committed
    wheel-bound `litai verify --gate html-observability` artifacts.

## Consequences

- **Positive:**
  - Opening `file://.../_build/index.html` immediately turns any Literate AI project into
    a rich, offline-capable, real-time visual web application with zero server setup.
  - Mixins (1.5.3), code modules, test pin caches, active build/test runs, and release
    performance bottlenecks become first-class, cross-linked, filterable citizens.
  - Continuous release-build performance assessment lives inside the repository's own
    observability surface rather than one-off chat analyses.
- **Tradeoffs & Safeguards:**
  - Dynamic `<script>` polling on `file://` is bounded to a tiny manifest (`state.js`)
    and defaults to a modest cadence (2s) with one-click Pause to avoid unnecessary disk
    activity.
  - Live mutation hooks are strictly fail-soft, atomic (`os.replace`), and bounded in
    size/latency so they never slow down or break builds, tests, or CI.
  - Module indexing (`modules.js`) is computed on explicit `litai render site` and
    lazily refreshed on authority/source mutations rather than on every trivial CLI
    invocation (which only updates `state.js`, `events.js`, and `perf.js`/`runs.js`).
