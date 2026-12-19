"""Self-contained zero-CDN, zero-server web application shell for `_build/index.html`.

Emits three static assets under `<OBJ_DIR>/`:
- `index.html` — top-level standalone entry point (works directly over `file://`)
- `site/app.css` — high-contrast dark/light responsive studio stylesheet
- `site/app.js` — reactive multi-view SPA, custom Canvas 2D graph engine,
  composable filter bar, inspector drawer, and zero-CORS `file://` live poller

All untrusted data is injected solely via `textContent` / DOM constructors.
"""
# ruff: noqa: E501

from __future__ import annotations

INDEX_HTML = """<!doctype html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Literate AI · Live Project Observability</title>
  <link rel="stylesheet" href="site/app.css">
</head>
<body>
  <header class="topbar" id="topbar">
    <div class="brand">
      <span class="brand-mark" aria-hidden="true">◈</span>
      <div>
        <div class="brand-title">
          <span id="hdr-project">Literate AI Project</span>
          <span class="pill pill-muted" id="hdr-version"></span>
          <span class="pill pill-git" id="hdr-git"></span>
          <span class="pill pill-prov" id="hdr-provenance"></span>
        </div>
        <div class="brand-sub" id="hdr-sub">Standalone real-time build-directory observability site</div>
      </div>
    </div>
    <div class="live-controls">
      <span class="live-badge" id="live-indicator" title="Live file:// shard watcher">
        <span class="pulse-dot"></span>
        <span id="live-status-text">LIVE</span>
      </span>
      <span class="pill pill-running" id="hdr-active-ops" hidden>0 running</span>
      <label class="ctrl-inline" for="poll-interval">
        <span>Watch</span>
        <select id="poll-interval" aria-label="Live poll interval">
          <option value="1000">1s</option>
          <option value="2000" selected>2s</option>
          <option value="5000">5s</option>
          <option value="0">Paused</option>
        </select>
      </label>
      <button type="button" class="btn btn-sm" id="btn-refresh">Refresh</button>
      <button type="button" class="btn btn-sm" id="btn-theme" title="Toggle dark/light theme">Theme</button>
    </div>
  </header>

  <nav class="view-tabs" id="view-tabs" role="tablist" aria-label="Observability views">
    <button type="button" role="tab" class="tab active" data-view="overview">Overview</button>
    <button type="button" role="tab" class="tab" data-view="graph">Graph</button>
    <button type="button" role="tab" class="tab" data-view="modules">Modules &amp; Tree</button>
    <button type="button" role="tab" class="tab" data-view="cache">Build &amp; Test Cache</button>
    <button type="button" role="tab" class="tab" data-view="perf">Performance &amp; Bottlenecks</button>
    <button type="button" role="tab" class="tab" data-view="activity">Live Activity <span class="tab-badge" id="badge-events">0</span></button>
    <button type="button" role="tab" class="tab" data-view="catalog">Catalog Table</button>
  </nav>

  <section class="filter-bar" id="filter-bar" aria-label="Global object filters">
    <div class="filter-row">
      <input type="search" id="flt-search" class="search-input"
             placeholder="Filter objects by ID, path, kind, mixin, module, status, or error..."
             aria-label="Search objects">
      <select id="flt-plane" aria-label="Plane filter">
        <option value="all">All Planes</option>
        <option value="authority">Authority</option>
        <option value="mixins">Mixins (1.5.3)</option>
        <option value="code">Code &amp; Modules</option>
        <option value="cache">Build &amp; Test Cache</option>
        <option value="runs">Runs &amp; Gates</option>
        <option value="perf">Performance</option>
      </select>
      <select id="flt-status" aria-label="Status filter">
        <option value="all">All Statuses</option>
        <option value="ok">OK / Hit / Pass</option>
        <option value="running">Running</option>
        <option value="problem">Failed / Miss / Corrupt</option>
        <option value="shadowed">Shadowed / Overridden</option>
        <option value="hotspot">High Blast Hotspot (&ge;25%)</option>
        <option value="changed">Changed Live</option>
      </select>
      <button type="button" class="btn btn-sm" id="btn-kinds-all">All Kinds</button>
      <button type="button" class="btn btn-sm" id="btn-kinds-none">Clear</button>
      <button type="button" class="btn btn-sm" id="btn-reset-filters">Reset</button>
      <span class="filter-count" id="flt-count">0 / 0 objects</span>
    </div>
    <div class="chip-row" id="kind-chips" aria-label="Object kind filters"></div>
    <div class="chip-row chip-row-edges" id="edge-chips" aria-label="Edge kind filters"></div>
  </section>

  <div class="workspace">
    <main class="main-pane" id="main-pane">
      <div class="empty-state">Loading observability channels from <code>site/data/*.js</code>...</div>
    </main>
    <aside class="inspector" id="inspector" aria-label="Object inspector">
      <div class="inspector-header">
        <h2 id="insp-title">Inspector</h2>
        <button type="button" class="btn btn-sm" id="insp-close" title="Clear selection">&times;</button>
      </div>
      <div class="inspector-body" id="insp-body">
        <p class="muted">Select any authority object, tracked skill mixin, code module, cached test pin, run, or bottleneck to inspect its metadata, relationships, blast radius, and verified source preview.</p>
      </div>
    </aside>
  </div>

  <footer class="footer">
    <span id="ftr-updated">Waiting for channels...</span>
    <span>Standalone <code>file://</code> web app &middot; Zero external CDN &middot; Atomic live shards under <code>site/data/</code></span>
  </footer>

  <script src="site/app.js"></script>
  <script src="site/data/state.js"></script>
  <script src="site/data/authority.js"></script>
  <script src="site/data/modules.js"></script>
  <script src="site/data/cache.js"></script>
  <script src="site/data/runs.js"></script>
  <script src="site/data/perf.js"></script>
  <script src="site/data/events.js"></script>
</body>
</html>
"""

APP_CSS = (
    """
:root {
  --bg: #0b1117;
  --bg-elev: #111923;
  --bg-card: #15202c;
  --bg-hover: #1b2938;
  --border: #243547;
  --text: #e6edf3;
  --muted: #8b9bb0;
  --accent: #38bdf8;
  --accent-soft: rgba(56, 189, 248, 0.14);
  --green: #22c55e;
  --amber: #f59e0b;
  --red: #ef4444;
  --violet: #a855f7;
  --teal: #14b8a6;
  --pink: #ec4899;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
}
[data-theme="light"] {
  --bg: #f3f6f8;
  --bg-elev: #ffffff;
  --bg-card: #ffffff;
  --bg-hover: #eaf1f5;
  --border: #cfdce5;
  --text: #13222f;
  --muted: #526577;
  --accent: #0284c7;
  --accent-soft: rgba(2, 132, 199, 0.12);
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; height: 100%; background: var(--bg); color: var(--text); font-family: var(--sans); font-size: 14px; line-height: 1.45; }
body { display: flex; flex-direction: column; min-height: 100vh; }
code, pre { font-family: var(--mono); font-size: 12px; }
.muted { color: var(--muted); }

.topbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 18px; background: var(--bg-elev); border-bottom: 1px solid var(--border); }
.brand { display: flex; align-items: center; gap: 10px; min-width: 0; }
.brand-mark { font-size: 22px; color: var(--accent); line-height: 1; }
.brand-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-weight: 700; font-size: 15px; }
.brand-sub { font-size: 12px; color: var(--muted); }
.live-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.ctrl-inline { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }

.pill { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; border: 1px solid var(--border); background: var(--bg-card); color: var(--text); white-space: nowrap; }
.pill-muted { color: var(--muted); }
.pill-git { color: var(--accent); border-color: rgba(56, 189, 248, 0.4); }
.pill-prov { color: var(--teal); border-color: rgba(20, 184, 166, 0.4); }
.pill-ok { color: var(--green); border-color: rgba(34, 197, 94, 0.45); background: rgba(34, 197, 94, 0.1); }
.pill-warn { color: var(--amber); border-color: rgba(245, 158, 11, 0.45); background: rgba(245, 158, 11, 0.1); }
.pill-err { color: var(--red); border-color: rgba(239, 68, 68, 0.45); background: rgba(239, 68, 68, 0.12); }
.pill-mixin { color: var(--violet); border-color: rgba(168, 85, 247, 0.5); background: rgba(168, 85, 247, 0.14); }
.pill-running { color: var(--accent); border-color: var(--accent); background: var(--accent-soft); }

.live-badge { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 999px; font-size: 11px; font-weight: 700; letter-spacing: 0.04em; background: rgba(34, 197, 94, 0.14); color: var(--green); border: 1px solid rgba(34, 197, 94, 0.45); }
.live-badge.paused { background: rgba(139, 155, 176, 0.14); color: var(--muted); border-color: var(--border); }
.pulse-dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
.live-badge:not(.paused) .pulse-dot { animation: pulse 1.6s infinite; }
@keyframes pulse { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.35; transform: scale(0.8); } }

select, input[type="search"], .btn { font: inherit; font-size: 12px; color: var(--text); background: var(--bg-card); border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; }
.btn { cursor: pointer; font-weight: 600; }
.btn:hover { background: var(--bg-hover); border-color: var(--accent); }
.btn-sm { padding: 4px 9px; font-size: 12px; }
.btn-active { background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }

.view-tabs { display: flex; flex-wrap: wrap; gap: 4px; padding: 8px 18px 0; background: var(--bg-elev); border-bottom: 1px solid var(--border); }
.tab { background: transparent; border: 1px solid transparent; border-bottom: none; border-radius: 6px 6px 0 0; color: var(--muted); padding: 7px 14px; cursor: pointer; font-weight: 600; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
.tab:hover { color: var(--text); background: var(--bg-hover); }
.tab.active { color: var(--accent); background: var(--bg); border-color: var(--border); margin-bottom: -1px; padding-bottom: 8px; }
.tab-badge { font-size: 10px; padding: 1px 6px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }

.filter-bar { padding: 10px 18px; background: var(--bg-elev); border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
.filter-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.search-input { flex: 1 1 260px; min-width: 180px; }
.filter-count { margin-left: auto; font-size: 12px; font-weight: 600; color: var(--muted); }
.chip-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.chip-row-edges { border-top: 1px dashed var(--border); padding-top: 6px; }
.chip-label { font-size: 11px; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; margin-right: 4px; }
.chip { display: inline-flex; align-items: center; gap: 5px; padding: 2px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; border: 1px solid var(--border); background: var(--bg-card); color: var(--muted); cursor: pointer; user-select: none; }
.chip.on { color: var(--text); border-color: var(--accent); background: var(--accent-soft); }
.chip-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }

.workspace { display: grid; grid-template-columns: minmax(0, 1fr) 370px; flex: 1 1 auto; min-height: 0; }
.main-pane { padding: 16px 18px 32px; overflow: auto; min-width: 0; }
.inspector { border-left: 1px solid var(--border); background: var(--bg-elev); display: flex; flex-direction: column; min-width: 0; overflow: auto; }
.inspector-header { display: flex; align-items: center; justify-content: space-between; padding: 12px 14px; border-bottom: 1px solid var(--border); position: sticky; top: 0; background: var(--bg-elev); z-index: 2; }
.inspector-header h2 { margin: 0; font-size: 14px; overflow-wrap: anywhere; }
.inspector-body { padding: 14px; display: flex; flex-direction: column; gap: 12px; overflow-wrap: anywhere; }

.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin-bottom: 16px; }
.kpi { background: var(--bg-card); border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }
.kpi-label { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
.kpi-value { font-size: 24px; font-weight: 800; margin: 4px 0 2px; line-height: 1.15; }
.kpi-sub { font-size: 12px; color: var(--muted); }

.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 14px; margin-bottom: 16px; }
.card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 8px; padding: 14px; min-width: 0; }
.card-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 0 0 10px; font-size: 14px; font-weight: 700; }

.bar-list { display: flex; flex-direction: column; gap: 7px; }
.bar-row { display: grid; grid-template-columns: minmax(140px, 230px) 1fr auto; align-items: center; gap: 10px; font-size: 12px; cursor: pointer; padding: 2px 4px; border-radius: 4px; }
.bar-row > :first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-row:hover { background: var(--bg-hover); }
.bar-track { height: 10px; border-radius: 999px; background: var(--bg); border: 1px solid var(--border); overflow: hidden; }
.bar-fill { height: 100%; border-radius: 999px; background: var(--accent); }

.graph-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 10px; }
.graph-wrap { position: relative; border: 1px solid var(--border); border-radius: 8px; background: var(--bg-card); overflow: hidden; height: 62vh; min-height: 440px; }
#graph-canvas { width: 100%; height: 100%; display: block; cursor: grab; }
#graph-canvas:active { cursor: grabbing; }
.graph-tooltip { position: absolute; pointer-events: none; background: var(--bg-elev); border: 1px solid var(--accent); border-radius: 6px; padding: 6px 9px; font-size: 12px; max-width: 300px; box-shadow: 0 8px 24px rgba(0,0,0,0.4); z-index: 4; }
.graph-legend { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 8px; font-size: 11px; color: var(--muted); }
.legend-item { display: inline-flex; align-items: center; gap: 5px; }

.tree-node { margin-left: 14px; border-left: 1px dashed var(--border); padding-left: 8px; }
.tree-dir { cursor: pointer; padding: 3px 6px; border-radius: 5px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
.tree-dir:hover { background: var(--bg-hover); }
.tree-leaf { cursor: pointer; padding: 3px 6px; border-radius: 5px; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
.tree-leaf:hover, .tree-leaf.selected { background: var(--bg-hover); }

.tbl-wrap { overflow: auto; max-height: 60vh; border: 1px solid var(--border); border-radius: 8px; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { position: sticky; top: 0; background: var(--bg-elev); font-weight: 700; cursor: pointer; user-select: none; white-space: nowrap; }
tr:hover td { background: var(--bg-hover); }
tr.selected td { background: var(--accent-soft); }
tr.live-flash td { outline: 1px solid var(--green); }

.finding { border: 1px solid var(--border); border-left: 4px solid var(--amber); border-radius: 6px; padding: 10px 12px; margin-bottom: 8px; background: var(--bg); }
.finding.high { border-left-color: var(--red); }
.finding-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; font-weight: 700; margin-bottom: 4px; }

.event-item { display: grid; grid-template-columns: auto 1fr auto; gap: 10px; align-items: baseline; padding: 7px 10px; border-bottom: 1px solid var(--border); font-size: 12px; }
.event-item:hover { background: var(--bg-hover); }

.kv-list { display: grid; grid-template-columns: auto 1fr; gap: 5px 10px; font-size: 12px; margin: 0; }
.kv-list dt { color: var(--muted); font-weight: 600; }
.kv-list dd { margin: 0; overflow-wrap: anywhere; }
.rel-link { display: block; width: 100%; text-align: left; background: var(--bg-card); border: 1px solid var(--border); border-radius: 5px; padding: 5px 8px; margin: 4px 0; color: var(--text); cursor: pointer; font-size: 12px; }
.rel-link:hover { border-color: var(--accent); background: var(--bg-hover); }
.code-box { background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 10px; overflow: auto; max-height: 280px; white-space: pre-wrap; overflow-wrap: anywhere; margin: 0; }

.footer { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px; padding: 7px 18px; font-size: 11px; color: var(--muted); background: var(--bg-elev); border-top: 1px solid var(--border); }
.empty-state { padding: 28px; text-align: center; color: var(--muted); border: 1px dashed var(--border); border-radius: 8px; }

@media (max-width: 980px) {
  .workspace { grid-template-columns: 1fr; }
  .inspector { border-left: none; border-top: 1px solid var(--border); max-height: 46vh; }
}
""".strip()
    + "\n"
)

APP_JS = r"""
(() => {
  "use strict";

  const KIND_COLORS = {
    repository: "#38bdf8",
    project: "#38bdf8",
    parent: "#60a5fa",
    component: "#22c55e",
    flavor: "#14b8a6",
    skill: "#f59e0b",
    mixin: "#a855f7",
    mcp: "#ec4899",
    workflow: "#fb923c",
    routing: "#eab308",
    doc: "#94a3b8",
    module: "#3b82f6",
    test: "#06b6d4",
    cache: "#84cc16",
    run: "#f43f5e",
    "perf-span": "#c084fc",
  };

  const EDGE_COLORS = {
    defines: "#38bdf8",
    "generation-input": "#14b8a6",
    "mixin-provides": "#a855f7",
    "shadowed-by": "#f59e0b",
    "flavor-selection": "#14b8a6",
    "component-dependency": "#22c55e",
    "repository-parent": "#60a5fa",
    "module-import": "#3b82f6",
    "test-covers": "#06b6d4",
    "workflow-route": "#fb923c",
  };

  const CHANNELS = ["state", "authority", "modules", "cache", "runs", "perf", "events"];

  const store = {
    channels: {},
    loadedVersions: {},
    objects: [],
    objectById: new Map(),
    edges: [],
    changedIds: new Set(),
    prevDigestsByObject: new Map(),
  };

  const ui = {
    view: "overview",
    search: "",
    plane: "all",
    status: "all",
    enabledKinds: new Set(Object.keys(KIND_COLORS)),
    enabledEdges: new Set(Object.keys(EDGE_COLORS)),
    selectedId: null,
    sortCol: "kind",
    sortAsc: true,
    graphLayout: "clustered",
    graphShowModules: false,
    pollMs: 2000,
    pollTimer: null,
    expandedDirs: new Set(["src", "tests", "skills", "components", "flavors"]),
    selectedRunId: null,
    graphState: {
      scale: 1,
      tx: 0,
      ty: 0,
      positions: new Map(),
      dragging: false,
      dragStartX: 0,
      dragStartY: 0,
      hoverId: null,
    },
  };

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = String(v);
        else if (k.startsWith("on") && typeof v === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (k === "style" && typeof v === "object") {
          Object.assign(node.style, v);
        } else {
          node.setAttribute(k, v === true ? "" : String(v));
        }
      }
    }
    if (children) {
      for (const child of Array.isArray(children) ? children : [children]) {
        if (child === null || child === undefined || child === false) continue;
        node.appendChild(
          typeof child === "string" || typeof child === "number"
            ? document.createTextNode(String(child))
            : child
        );
      }
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function fmtBytes(n) {
    if (n === null || n === undefined) return "—";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function fmtMs(ms) {
    if (ms === null || ms === undefined) return "—";
    if (ms < 1000) return `${Math.round(ms)} ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(2)} s`;
    const m = Math.floor(ms / 60000);
    const s = Math.round((ms % 60000) / 1000);
    return `${m}m ${s}s`;
  }

  function kindColor(kind) {
    return KIND_COLORS[kind] || "#94a3b8";
  }

  function edgeColor(kind) {
    return EDGE_COLORS[kind] || "#64748b";
  }

  function planeForKind(kind) {
    if (kind === "mixin") return "mixins";
    if (kind === "module" || kind === "test") return "code";
    if (kind === "cache") return "cache";
    if (kind === "run") return "runs";
    if (kind === "perf-span") return "perf";
    return "authority";
  }

  function rebuildUniverse() {
    const objects = [];
    const edges = [];
    const auth = store.channels.authority;
    const mods = store.channels.modules;
    const cache = store.channels.cache;
    const runs = store.channels.runs;
    const perf = store.channels.perf;

    const shadowedTargets = new Set();
    if (auth && Array.isArray(auth.edges)) {
      for (const e of auth.edges) {
        edges.push({
          source: e.source,
          target: e.target,
          kind: e.kind || "reference",
          label: e.label || e.kind || "",
        });
        if (e.kind === "shadowed-by") {
          shadowedTargets.add(e.source);
          shadowedTargets.add(e.target);
        }
      }
    }

    const mixinById = new Map();
    if (auth && Array.isArray(auth.mixins)) {
      for (const m of auth.mixins) mixinById.set(`mixin:${m.mixin_id}`, m);
    }

    if (auth && Array.isArray(auth.nodes)) {
      for (const n of auth.nodes) {
        const mixinMeta = mixinById.get(n.id) || null;
        const isShadowed = shadowedTargets.has(n.id);
        objects.push({
          id: n.id,
          kind: n.kind,
          plane: planeForKind(n.kind),
          label: n.label || n.id,
          path: n.properties?.path || "",
          status: isShadowed ? "shadowed" : "ok",
          blastRatio: 0,
          metrics: mixinMeta
            ? `${mixinMeta.kind} · ${(mixinMeta.files || []).length} files · ${(mixinMeta.overrides || []).length} overrides`
            : n.project_id || "",
          props: n.properties || {},
          mixinMeta,
          excerpt: (auth.excerpts && auth.excerpts[n.id]) || null,
          fingerprint: `${n.id}|${n.label}|${JSON.stringify(n.properties || {})}`,
        });
      }
    }

    if (mods && Array.isArray(mods.modules)) {
      for (const m of mods.modules) {
        const isHot = (m.test_blast_ratio || 0) >= 0.25;
        objects.push({
          id: m.id,
          kind: m.kind,
          plane: "code",
          label: m.module || m.path,
          path: m.path,
          status: isHot ? "hotspot" : "ok",
          blastRatio: m.test_blast_ratio || 0,
          metrics: m.kind === "module"
            ? `${m.language} · in:${m.imported_by_count} out:${m.imports_count} · blast:${m.test_blast_count} (${(m.test_blast_ratio * 100).toFixed(1)}%)`
            : `${m.language} · imports:${m.imports_count}`,
          props: m,
          fingerprint: `${m.id}|${m.bytes}|${m.test_blast_count}`,
        });
      }
      if (Array.isArray(mods.edges)) {
        for (const e of mods.edges) {
          edges.push({ source: e.source, target: e.target, kind: e.kind, label: e.kind });
        }
      }
    }

    if (cache && cache.test_pin_cache && Array.isArray(cache.test_pin_cache.entries)) {
      for (const entry of cache.test_pin_cache.entries) {
        objects.push({
          id: entry.id,
          kind: "cache",
          plane: "cache",
          label: entry.test_module,
          path: entry.test_module,
          status: cache.test_pin_cache.corrupt ? "problem" : "ok",
          blastRatio: 0,
          metrics: `pin:${String(entry.pin_digest || "").slice(0, 14)}`,
          props: entry,
          fingerprint: `${entry.id}|${entry.pin_digest}|${entry.passed_at}`,
        });
      }
    }

    if (runs && Array.isArray(runs.runs)) {
      for (const r of runs.runs) {
        const st = r.state === "running" ? "running" : r.state === "failed" ? "problem" : "ok";
        objects.push({
          id: r.id,
          kind: "run",
          plane: "runs",
          label: `${r.operation} (${r.run_id})`,
          path: r.run_id,
          status: st,
          blastRatio: 0,
          metrics: `${r.state} · ${r.node_count} nodes`,
          props: r,
          fingerprint: `${r.id}|${r.state}|${r.node_count}|${r.ended_at}`,
        });
      }
    }

    if (perf && Array.isArray(perf.spans)) {
      const recent = perf.spans.slice(-150);
      for (let i = 0; i < recent.length; i++) {
        const s = recent[i];
        const sid = `perf:${s.run_id || i}:${s.stage}:${s.started_at || i}`;
        objects.push({
          id: sid,
          kind: "perf-span",
          plane: "perf",
          label: `${s.stage} (${fmtMs(s.duration_ms)})`,
          path: s.target_id || "",
          status: s.ok === false ? "problem" : "ok",
          blastRatio: 0,
          metrics: `${fmtMs(s.duration_ms)} · ${s.ok === false ? (s.error_code || "failed") : "ok"}`,
          props: s,
          fingerprint: `${sid}|${s.duration_ms}|${s.ok}`,
        });
      }
    }

    // Track live mutations between refreshes.
    const nextChanged = new Set();
    if (store.prevDigestsByObject.size > 0) {
      for (const obj of objects) {
        const prev = store.prevDigestsByObject.get(obj.id);
        if (prev !== undefined && prev !== obj.fingerprint) {
          nextChanged.add(obj.id);
        } else if (prev === undefined) {
          nextChanged.add(obj.id);
        }
      }
    }
    store.prevDigestsByObject.clear();
    for (const obj of objects) store.prevDigestsByObject.set(obj.id, obj.fingerprint);
    if (nextChanged.size > 0) {
      for (const id of nextChanged) store.changedIds.add(id);
    }

    store.objects = objects;
    store.objectById = new Map(objects.map((o) => [o.id, o]));
    store.edges = edges;
  }

  function filteredObjects() {
    const q = ui.search.trim().toLowerCase();
    return store.objects.filter((obj) => {
      if (!ui.enabledKinds.has(obj.kind)) return false;
      if (ui.plane !== "all") {
        if (ui.plane === "mixins") {
          if (obj.kind !== "mixin" && !String(obj.path).includes("/mixins/")) return false;
        } else if (obj.plane !== ui.plane) {
          return false;
        }
      }
      if (ui.status !== "all") {
        if (ui.status === "changed") {
          if (!store.changedIds.has(obj.id)) return false;
        } else if (ui.status === "hotspot") {
          if (obj.blastRatio < 0.25) return false;
        } else if (obj.status !== ui.status) {
          return false;
        }
      }
      if (q) {
        const hay = `${obj.id} ${obj.label} ${obj.path} ${obj.kind} ${obj.metrics}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function syncHeader() {
    const st = store.channels.state;
    if (!st) return;
    document.getElementById("hdr-project").textContent = st.project_id || "Literate AI Project";
    const prov = st.provenance || {};
    document.getElementById("hdr-version").textContent = prov.distribution_version ? `v${prov.distribution_version}` : "";
    const git = prov.git || {};
    const gitText = git.branch
      ? `${git.branch}${git.commit ? " @ " + git.commit : ""}${git.dirty ? ` (${git.dirty_count} dirty)` : " (clean)"}`
      : "no git";
    document.getElementById("hdr-git").textContent = gitText;
    const provEl = document.getElementById("hdr-provenance");
    provEl.textContent = prov.mode === "installed-wheel" ? "wheel-attested" : "editable-dev";
    const activeOps = Number(st.active_operations || 0);
    const activeEl = document.getElementById("hdr-active-ops");
    activeEl.hidden = activeOps <= 0;
    activeEl.textContent = `${activeOps} running`;

    const ev = store.channels.events;
    document.getElementById("badge-events").textContent = String((ev && ev.events ? ev.events.length : 0));
    document.getElementById("ftr-updated").textContent =
      `Site seq #${st.seq || 0} · updated ${st.updated_at || "—"} · ${store.objects.length} indexed objects`;
  }

  function renderFilterChips() {
    const counts = {};
    for (const obj of store.objects) counts[obj.kind] = (counts[obj.kind] || 0) + 1;
    const kindRow = document.getElementById("kind-chips");
    clear(kindRow);
    kindRow.appendChild(el("span", { class: "chip-label", text: "Objects" }));
    for (const kind of Object.keys(KIND_COLORS)) {
      const cnt = counts[kind] || 0;
      const on = ui.enabledKinds.has(kind);
      kindRow.appendChild(
        el(
          "button",
          {
            type: "button",
            class: `chip${on ? " on" : ""}`,
            onClick: () => {
              if (ui.enabledKinds.has(kind)) ui.enabledKinds.delete(kind);
              else ui.enabledKinds.add(kind);
              saveHash();
              renderAll();
            },
          },
          [
            el("span", { class: "chip-dot", style: { background: kindColor(kind) } }),
            `${kind} (${cnt})`,
          ]
        )
      );
    }

    const edgeCounts = {};
    for (const e of store.edges) edgeCounts[e.kind] = (edgeCounts[e.kind] || 0) + 1;
    const edgeRow = document.getElementById("edge-chips");
    clear(edgeRow);
    edgeRow.appendChild(el("span", { class: "chip-label", text: "Edges" }));
    for (const ek of Object.keys(EDGE_COLORS)) {
      const on = ui.enabledEdges.has(ek);
      edgeRow.appendChild(
        el(
          "button",
          {
            type: "button",
            class: `chip${on ? " on" : ""}`,
            onClick: () => {
              if (ui.enabledEdges.has(ek)) ui.enabledEdges.delete(ek);
              else ui.enabledEdges.add(ek);
              saveHash();
              renderAll();
            },
          },
          [
            el("span", { class: "chip-dot", style: { background: edgeColor(ek) } }),
            `${ek} (${edgeCounts[ek] || 0})`,
          ]
        )
      );
    }
  }

  function selectObject(id) {
    ui.selectedId = id;
    saveHash();
    renderInspector();
    if (ui.view === "graph") drawGraph();
  }

  function renderInspector() {
    const titleEl = document.getElementById("insp-title");
    const body = document.getElementById("insp-body");
    clear(body);
    const obj = ui.selectedId ? store.objectById.get(ui.selectedId) : null;
    if (!obj) {
      titleEl.textContent = "Inspector";
      body.appendChild(
        el("p", {
          class: "muted",
          text: "Select any authority object, tracked skill mixin, code module, cached test pin, run, or bottleneck to inspect its metadata, relationships, blast radius, and source preview.",
        })
      );
      return;
    }

    titleEl.textContent = obj.label;
    body.appendChild(
      el("div", { class: "chip-row" }, [
        el("span", {
          class: "pill",
          style: { borderColor: kindColor(obj.kind), color: kindColor(obj.kind) },
          text: obj.kind,
        }),
        el("span", { class: "pill pill-muted", text: obj.plane }),
        el("span", {
          class: `pill ${obj.status === "problem" ? "pill-err" : obj.status === "running" ? "pill-running" : obj.status === "shadowed" || obj.status === "hotspot" ? "pill-warn" : "pill-ok"}`,
          text: obj.status,
        }),
        store.changedIds.has(obj.id)
          ? el("span", { class: "pill pill-ok", text: "LIVE UPDATED" })
          : null,
      ])
    );

    const dl = el("dl", { class: "kv-list" });
    const addKv = (k, v) => {
      if (v === null || v === undefined || v === "") return;
      dl.appendChild(el("dt", { text: k }));
      dl.appendChild(el("dd", { text: typeof v === "object" ? JSON.stringify(v) : String(v) }));
    };
    addKv("ID", obj.id);
    addKv("Path", obj.path);
    addKv("Summary", obj.metrics);

    if (obj.mixinMeta) {
      addKv("Mixin kind", obj.mixinMeta.kind);
      addKv("Source URL", obj.mixinMeta.source_url);
      addKv("Revision", obj.mixinMeta.revision);
      addKv("Commit", obj.mixinMeta.commit);
      addKv("Destination", obj.mixinMeta.destination_root);
      if (Array.isArray(obj.mixinMeta.overrides) && obj.mixinMeta.overrides.length) {
        addKv(
          "Overrides",
          obj.mixinMeta.overrides.map((o) => `${o.target} <- ${o.source}`).join(", ")
        );
      }
      addKv("Files", (obj.mixinMeta.files || []).length);
    } else if (obj.props && typeof obj.props === "object") {
      for (const [k, v] of Object.entries(obj.props)) {
        if (["imports", "imported_by", "nodes", "text"].includes(k)) continue;
        addKv(k, v);
      }
    }
    body.appendChild(dl);

    // Relationships
    const outEdges = store.edges.filter((e) => e.source === obj.id);
    const inEdges = store.edges.filter((e) => e.target === obj.id);
    if (outEdges.length || inEdges.length) {
      body.appendChild(
        el("h3", {
          style: { margin: "6px 0 2px", fontSize: "12px" },
          text: `Relationships (${outEdges.length} out · ${inEdges.length} in)`,
        })
      );
      const relWrap = el("div");
      for (const e of outEdges.slice(0, 25)) {
        relWrap.appendChild(
          el("button", {
            type: "button",
            class: "rel-link",
            text: `→ [${e.kind}] ${e.target}`,
            onClick: () => selectObject(e.target),
          })
        );
      }
      for (const e of inEdges.slice(0, 25)) {
        relWrap.appendChild(
          el("button", {
            type: "button",
            class: "rel-link",
            text: `← [${e.kind}] ${e.source}`,
            onClick: () => selectObject(e.source),
          })
        );
      }
      body.appendChild(relWrap);
    }

    if (obj.excerpt && obj.excerpt.text) {
      body.appendChild(
        el("h3", {
          style: { margin: "6px 0 2px", fontSize: "12px" },
          text: `Verified Source Preview (${fmtBytes(obj.excerpt.bytes)}${obj.excerpt.truncated ? ", truncated" : ""})`,
        })
      );
      body.appendChild(el("div", { class: "muted", style: { fontSize: "11px" }, text: obj.excerpt.sha256 }));
      body.appendChild(el("pre", { class: "code-box", text: obj.excerpt.text }));
    }
  }

  // ---------- VIEW 1: OVERVIEW ----------
  function renderOverview(pane, filtered) {
    const auth = store.channels.authority || {};
    const mods = store.channels.modules || {};
    const cache = store.channels.cache || {};
    const runs = store.channels.runs || {};
    const perf = store.channels.perf || {};
    const events = store.channels.events || {};

    const aSum = auth.summary || {};
    const mSum = mods.summary || {};
    const cSum = cache.summary || {};
    const rSum = runs.summary || {};
    const pSum = perf.summary || {};

    pane.appendChild(
      el("div", { class: "kpi-grid" }, [
        kpiCard("Visible / Total Objects", `${filtered.length} / ${store.objects.length}`, "Filtered across all planes"),
        kpiCard("Authority & Mixins", `${aSum.node_count || 0}`, `${aSum.mixin_count || 0} mixins · ${aSum.override_count || 0} overrides`, "#a855f7"),
        kpiCard("Code & Test Modules", `${mSum.total_files || 0}`, `${mSum.code_modules || 0} code · ${mSum.test_modules || 0} tests · ${mSum.high_blast_hotspots || 0} hotspots`, "#3b82f6"),
        kpiCard(
          "Test Pin Cache",
          cSum.total_test_modules ? `${Math.round((cSum.pin_coverage_ratio || 0) * 100)}%` : `${cSum.cached_test_pins || 0}`,
          `${cSum.cached_test_pins || 0} / ${cSum.total_test_modules || 0} cached${cSum.pin_corrupt ? " (CORRUPT)" : ""}`,
          cSum.pin_corrupt ? "#ef4444" : "#22c55e"
        ),
        kpiCard(
          "Runs & Verification",
          cSum.verification_ok === true ? "PASS" : cSum.verification_ok === false ? "FAIL" : `${rSum.total_runs || 0} runs`,
          `${rSum.running_runs || 0} running · ${rSum.passed_runs || 0} passed · ${rSum.failed_runs || 0} failed`,
          rSum.failed_runs > 0 || cSum.verification_ok === false ? "#ef4444" : "#22c55e"
        ),
        kpiCard(
          "Perf & Bottlenecks",
          `${pSum.bottleneck_count || 0} findings`,
          `${pSum.span_count || 0} spans · slowest ${fmtMs(pSum.slowest_stage_max_ms || 0)}`,
          (pSum.bottleneck_count || 0) > 0 ? "#f59e0b" : "#14b8a6"
        ),
      ])
    );

    // Object distribution + Mixins spotlight
    const distCounts = {};
    for (const o of filtered) distCounts[o.kind] = (distCounts[o.kind] || 0) + 1;
    const maxDist = Math.max(1, ...Object.values(distCounts));
    const barList = el("div", { class: "bar-list" });
    for (const [k, v] of Object.entries(distCounts).sort((a, b) => b[1] - a[1])) {
      barList.appendChild(
        el(
          "div",
          {
            class: "bar-row",
            onClick: () => {
              ui.enabledKinds = new Set([k]);
              ui.view = "catalog";
              renderAll();
            },
          },
          [
            el("span", { text: k }),
            el("div", { class: "bar-track" }, [
              el("div", { class: "bar-fill", style: { width: `${(v / maxDist) * 100}%`, background: kindColor(k) } }),
            ]),
            el("strong", { text: String(v) }),
          ]
        )
      );
    }

    const mixinCard = el("div", { class: "card" }, [
      el("div", { class: "card-title" }, [
        el("span", { text: "Tracked Skill Mixins (ADR 0090 / 1.5.3)" }),
        el("span", { class: "pill pill-mixin", text: `${(auth.mixins || []).length} attached` }),
      ]),
    ]);
    if (auth.mixins && auth.mixins.length) {
      for (const m of auth.mixins) {
        mixinCard.appendChild(
          el("button", {
            type: "button",
            class: "rel-link",
            onClick: () => selectObject(`mixin:${m.mixin_id}`),
          }, [
            el("strong", { text: m.mixin_id }),
            ` · ${m.kind} · ${m.revision} (${String(m.commit || "").slice(0, 8)}) · ${(m.files || []).length} files`,
          ])
        );
      }
    } else {
      mixinCard.appendChild(
        el("p", {
          class: "muted",
          text: "No tracked skill mixins attached yet. Attach one with `litai skills mixin add URL[#REV]` or `litai catalog copy ... --track` and watch it appear live here.",
        })
      );
    }

    pane.appendChild(
      el("div", { class: "grid-2" }, [
        el("div", { class: "card" }, [
          el("div", { class: "card-title", text: "Filtered Object Distribution" }),
          barList.childNodes.length ? barList : el("p", { class: "muted", text: "No objects match active filters." }),
        ]),
        mixinCard,
      ])
    );

    // Top bottlenecks + Recent live events
    const bottleCard = el("div", { class: "card" }, [
      el("div", { class: "card-title" }, [
        el("span", { text: "Top Performance & Release Bottlenecks" }),
        el("button", { type: "button", class: "btn btn-sm", text: "Open Studio →", onClick: () => switchView("perf") }),
      ]),
    ]);
    const bottles = (perf.bottlenecks || []).slice(0, 5);
    if (bottles.length) {
      for (const b of bottles) {
        bottleCard.appendChild(renderFindingCard(b));
      }
    } else {
      bottleCard.appendChild(el("p", { class: "muted", text: "No active performance bottlenecks detected." }));
    }

    const evCard = el("div", { class: "card" }, [
      el("div", { class: "card-title" }, [
        el("span", { text: "Recent Real-Time Mutations" }),
        el("button", { type: "button", class: "btn btn-sm", text: "All Activity →", onClick: () => switchView("activity") }),
      ]),
    ]);
    const evList = (events.events || []).slice(-8).reverse();
    if (evList.length) {
      for (const item of evList) evCard.appendChild(renderEventRow(item));
    } else {
      evCard.appendChild(el("p", { class: "muted", text: "Run any litai command while this page is open to see live mutations stream in." }));
    }

    pane.appendChild(el("div", { class: "grid-2" }, [bottleCard, evCard]));
  }

  function kpiCard(label, value, sub, color) {
    return el("div", { class: "kpi" }, [
      el("div", { class: "kpi-label", text: label }),
      el("div", { class: "kpi-value", style: color ? { color } : null, text: value }),
      el("div", { class: "kpi-sub", text: sub }),
    ]);
  }

  function renderFindingCard(b) {
    return el(
      "div",
      {
        class: `finding${b.severity === "high" ? " high" : ""}`,
        style: b.target_id ? { cursor: "pointer" } : null,
        onClick: b.target_id ? () => selectObject(b.target_id) : null,
      },
      [
        el("div", { class: "finding-head" }, [
          el("span", { text: b.title }),
          el("span", { class: `pill ${b.severity === "high" ? "pill-err" : "pill-warn"}`, text: b.metric }),
        ]),
        el("div", { class: "muted", style: { fontSize: "12px" }, text: b.recommendation }),
      ]
    );
  }

  function renderEventRow(item) {
    return el("div", { class: "event-item" }, [
      el("span", {
        class: `pill ${item.status === "failed" ? "pill-err" : item.status === "running" ? "pill-running" : "pill-ok"}`,
        text: item.kind || "event",
      }),
      el("div", {}, [
        el("div", { text: item.summary || "" }),
        item.channel ? el("div", { class: "muted", style: { fontSize: "11px" }, text: `channel: ${item.channel}` }) : null,
      ]),
      el("span", { class: "muted", style: { fontSize: "11px", whiteSpace: "nowrap" }, text: item.timestamp || "" }),
    ]);
  }

  // ---------- VIEW 2: INTERACTIVE GRAPH (ZERO-CDN CANVAS 2D) ----------
  function computeGraphNodesAndEdges(filtered) {
    const allowed = filtered.filter((o) => {
      if (o.kind === "cache" || o.kind === "perf-span") return false;
      if (!ui.graphShowModules && (o.kind === "module" || o.kind === "test")) return false;
      return true;
    });
    const cap = allowed.slice(0, 400);
    const idSet = new Set(cap.map((o) => o.id));
    const visEdges = store.edges.filter(
      (e) => ui.enabledEdges.has(e.kind) && idSet.has(e.source) && idSet.has(e.target)
    );
    return { nodes: cap, edges: visEdges };
  }

  function layoutGraph(nodes, edges, width, height) {
    const pos = new Map();
    if (!nodes.length) return pos;
    const cx = width / 2;
    const cy = height / 2;

    if (ui.graphLayout === "clustered") {
      const groups = new Map();
      for (const n of nodes) {
        const g = groups.get(n.kind) || [];
        g.push(n);
        groups.set(n.kind, g);
      }
      const keys = Array.from(groups.keys());
      const cols = Math.max(1, Math.ceil(Math.sqrt(keys.length)));
      const rows = Math.ceil(keys.length / cols);
      const cellW = width / cols;
      const cellH = height / rows;
      keys.forEach((k, idx) => {
        const gx = (idx % cols) * cellW + cellW / 2;
        const gy = Math.floor(idx / cols) * cellH + cellH / 2;
        const list = groups.get(k);
        const rad = Math.min(cellW, cellH) * 0.34;
        list.forEach((n, i) => {
          const angle = (2 * Math.PI * i) / Math.max(1, list.length);
          const ring = list.length > 18 ? 0.55 + 0.45 * ((i % 3) / 2) : 1;
          pos.set(n.id, {
            x: gx + Math.cos(angle) * rad * ring,
            y: gy + Math.sin(angle) * rad * ring,
          });
        });
      });
    } else if (ui.graphLayout === "dag") {
      const order = ["parent", "project", "mixin", "component", "flavor", "skill", "mcp", "workflow", "routing", "doc", "module", "test", "run"];
      const byLayer = new Map();
      for (const n of nodes) {
        const layer = Math.max(0, order.indexOf(n.kind));
        const arr = byLayer.get(layer) || [];
        arr.push(n);
        byLayer.set(layer, arr);
      }
      const layers = Array.from(byLayer.keys()).sort((a, b) => a - b);
      const yStep = height / Math.max(1, layers.length + 1);
      layers.forEach((layer, li) => {
        const arr = byLayer.get(layer);
        const xStep = width / Math.max(1, arr.length + 1);
        arr.forEach((n, ni) => {
          pos.set(n.id, { x: (ni + 1) * xStep, y: (li + 1) * yStep });
        });
      });
    } else if (ui.graphLayout === "radial") {
      const focus = ui.selectedId && nodes.some((n) => n.id === ui.selectedId) ? ui.selectedId : nodes[0].id;
      const neighbors = new Set();
      for (const e of edges) {
        if (e.source === focus) neighbors.add(e.target);
        if (e.target === focus) neighbors.add(e.source);
      }
      pos.set(focus, { x: cx, y: cy });
      const ring1 = nodes.filter((n) => n.id !== focus && neighbors.has(n.id));
      const ring2 = nodes.filter((n) => n.id !== focus && !neighbors.has(n.id));
      const r1 = Math.min(width, height) * 0.24;
      const r2 = Math.min(width, height) * 0.44;
      ring1.forEach((n, i) => {
        const a = (2 * Math.PI * i) / Math.max(1, ring1.length);
        pos.set(n.id, { x: cx + Math.cos(a) * r1, y: cy + Math.sin(a) * r1 });
      });
      ring2.forEach((n, i) => {
        const a = (2 * Math.PI * i) / Math.max(1, ring2.length);
        pos.set(n.id, { x: cx + Math.cos(a) * r2, y: cy + Math.sin(a) * r2 });
      });
    } else {
      // Deterministic lightweight force-directed relaxation
      const nCount = nodes.length;
      const r = Math.min(width, height) * 0.36;
      const pts = nodes.map((n, i) => {
        const a = (2 * Math.PI * i) / Math.max(1, nCount);
        return { id: n.id, x: cx + Math.cos(a) * r, y: cy + Math.sin(a) * r, vx: 0, vy: 0 };
      });
      const idxById = new Map(pts.map((p, i) => [p.id, i]));
      const iters = nCount > 180 ? 35 : 70;
      for (let it = 0; it < iters; it++) {
        for (let i = 0; i < nCount; i++) {
          for (let j = i + 1; j < nCount; j++) {
            const dx = pts[i].x - pts[j].x;
            const dy = pts[i].y - pts[j].y;
            const d2 = dx * dx + dy * dy + 25;
            const f = 900 / d2;
            pts[i].vx += dx * f;
            pts[i].vy += dy * f;
            pts[j].vx -= dx * f;
            pts[j].vy -= dy * f;
          }
        }
        for (const e of edges) {
          const a = idxById.get(e.source);
          const b = idxById.get(e.target);
          if (a === undefined || b === undefined) continue;
          const dx = pts[b].x - pts[a].x;
          const dy = pts[b].y - pts[a].y;
          pts[a].vx += dx * 0.025;
          pts[a].vy += dy * 0.025;
          pts[b].vx -= dx * 0.025;
          pts[b].vy -= dy * 0.025;
        }
        for (const p of pts) {
          p.vx = (p.vx + (cx - p.x) * 0.015) * 0.78;
          p.vy = (p.vy + (cy - p.y) * 0.015) * 0.78;
          p.x = Math.max(24, Math.min(width - 24, p.x + p.vx));
          p.y = Math.max(24, Math.min(height - 24, p.y + p.vy));
        }
      }
      for (const p of pts) pos.set(p.id, { x: p.x, y: p.y });
    }
    return pos;
  }

  let currentGraphData = { nodes: [], edges: [] };

  function renderGraphView(pane, filtered) {
    currentGraphData = computeGraphNodesAndEdges(filtered);
    const toolbar = el("div", { class: "graph-toolbar" }, [
      el("label", { class: "ctrl-inline" }, [
        "Layout",
        (() => {
          const sel = el("select", {
            onChange: (e) => {
              ui.graphLayout = e.target.value;
              ui.graphState.positions.clear();
              drawGraph();
            },
          }, [
            el("option", { value: "clustered", text: "Clustered by Kind", selected: ui.graphLayout === "clustered" }),
            el("option", { value: "dag", text: "Layered DAG", selected: ui.graphLayout === "dag" }),
            el("option", { value: "force", text: "Force-Directed", selected: ui.graphLayout === "force" }),
            el("option", { value: "radial", text: "Radial Focus", selected: ui.graphLayout === "radial" }),
          ]);
          return sel;
        })(),
      ]),
      el("button", {
        type: "button",
        class: `btn btn-sm${ui.graphShowModules ? " btn-active" : ""}`,
        text: ui.graphShowModules ? "Hide Code Modules" : "Include Code Modules",
        onClick: () => {
          ui.graphShowModules = !ui.graphShowModules;
          ui.graphState.positions.clear();
          renderAll();
        },
      }),
      el("button", { type: "button", class: "btn btn-sm", text: "Zoom +", onClick: () => { ui.graphState.scale *= 1.25; drawGraph(); } }),
      el("button", { type: "button", class: "btn btn-sm", text: "Zoom -", onClick: () => { ui.graphState.scale /= 1.25; drawGraph(); } }),
      el("button", { type: "button", class: "btn btn-sm", text: "Fit", onClick: () => { ui.graphState.scale = 1; ui.graphState.tx = 0; ui.graphState.ty = 0; drawGraph(); } }),
      el("span", { class: "muted", style: { marginLeft: "auto", fontSize: "12px" }, text: `${currentGraphData.nodes.length} nodes · ${currentGraphData.edges.length} edges` }),
    ]);

    const wrap = el("div", { class: "graph-wrap" });
    const canvas = el("canvas", { id: "graph-canvas" });
    const tooltip = el("div", { class: "graph-tooltip", id: "graph-tooltip", hidden: true });
    wrap.appendChild(canvas);
    wrap.appendChild(tooltip);

    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const factor = ev.deltaY < 0 ? 1.12 : 0.89;
      ui.graphState.scale = Math.max(0.25, Math.min(5, ui.graphState.scale * factor));
      drawGraph();
    }, { passive: false });

    canvas.addEventListener("mousedown", (ev) => {
      ui.graphState.dragging = true;
      ui.graphState.dragStartX = ev.clientX - ui.graphState.tx;
      ui.graphState.dragStartY = ev.clientY - ui.graphState.ty;
    });
    canvas.addEventListener("mousemove", (ev) => {
      const rect = canvas.getBoundingClientRect();
      if (ui.graphState.dragging) {
        ui.graphState.tx = ev.clientX - ui.graphState.dragStartX;
        ui.graphState.ty = ev.clientY - ui.graphState.dragStartY;
        drawGraph();
        return;
      }
      const hit = hitTestGraph(ev.clientX - rect.left, ev.clientY - rect.top);
      ui.graphState.hoverId = hit ? hit.id : null;
      if (hit) {
        tooltip.hidden = false;
        tooltip.style.left = `${Math.min(rect.width - 220, ev.clientX - rect.left + 12)}px`;
        tooltip.style.top = `${Math.max(8, ev.clientY - rect.top + 12)}px`;
        tooltip.textContent = `[${hit.kind}] ${hit.label}${hit.metrics ? " — " + hit.metrics : ""}`;
      } else {
        tooltip.hidden = true;
      }
    });
    canvas.addEventListener("click", (ev) => {
      const rect = canvas.getBoundingClientRect();
      const hit = hitTestGraph(ev.clientX - rect.left, ev.clientY - rect.top);
      if (hit) selectObject(hit.id);
    });

    const legend = el("div", { class: "graph-legend" }, [
      el("span", { class: "legend-item" }, [el("span", { class: "chip-dot", style: { background: "#a855f7" } }), "Mixin (dashed horizontal)"]),
      el("span", { class: "legend-item" }, [el("span", { class: "chip-dot", style: { background: "#f59e0b" } }), "Shadowed Override"]),
      el("span", { class: "legend-item" }, [el("span", { class: "chip-dot", style: { background: "#22c55e" } }), "Component"]),
      el("span", { class: "legend-item" }, [el("span", { class: "chip-dot", style: { background: "#14b8a6" } }), "Flavor"]),
      el("span", { class: "legend-item" }, [el("span", { class: "chip-dot", style: { background: "#3b82f6" } }), "Code Module"]),
    ]);

    pane.appendChild(toolbar);
    pane.appendChild(wrap);
    pane.appendChild(legend);
    requestAnimationFrame(() => drawGraph());
  }

  function hitTestGraph(mx, my) {
    const { scale, tx, ty, positions } = ui.graphState;
    const gx = (mx - tx) / scale;
    const gy = (my - ty) / scale;
    for (const n of currentGraphData.nodes) {
      const p = positions.get(n.id);
      if (!p) continue;
      const dx = p.x - gx;
      const dy = p.y - gy;
      if (dx * dx + dy * dy <= 144) return n;
    }
    return null;
  }

  function drawGraph() {
    const canvas = document.getElementById("graph-canvas");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(300, Math.floor(rect.width));
    const h = Math.max(300, Math.floor(rect.height));
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr;
      canvas.height = h * dpr;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const { nodes, edges } = currentGraphData;
    if (!nodes.length) {
      ctx.fillStyle = "#8b9bb0";
      ctx.font = "13px system-ui, sans-serif";
      ctx.fillText("No graph nodes match active filters.", 20, 32);
      return;
    }

    if (ui.graphState.positions.size !== nodes.length) {
      ui.graphState.positions = layoutGraph(nodes, edges, w, h);
    }

    ctx.save();
    ctx.translate(ui.graphState.tx, ui.graphState.ty);
    ctx.scale(ui.graphState.scale, ui.graphState.scale);

    // Draw edges
    for (const e of edges) {
      const a = ui.graphState.positions.get(e.source);
      const b = ui.graphState.positions.get(e.target);
      if (!a || !b) continue;
      const focused = ui.selectedId && (e.source === ui.selectedId || e.target === ui.selectedId);
      ctx.save();
      ctx.beginPath();
      if (e.kind === "mixin-provides" || e.kind === "shadowed-by") {
        ctx.setLineDash([5, 4]);
      }
      ctx.strokeStyle = edgeColor(e.kind);
      ctx.globalAlpha = ui.selectedId ? (focused ? 0.95 : 0.14) : 0.42;
      ctx.lineWidth = focused ? 2.2 : 1.1;
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
      ctx.restore();
    }

    // Draw nodes
    const textColor = document.documentElement.getAttribute("data-theme") === "light" ? "#13222f" : "#e6edf3";
    for (const n of nodes) {
      const p = ui.graphState.positions.get(n.id);
      if (!p) continue;
      const selected = n.id === ui.selectedId;
      const changed = store.changedIds.has(n.id);
      const r = selected ? 9 : n.kind === "project" || n.kind === "mixin" ? 8 : 6;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = kindColor(n.kind);
      ctx.fill();
      if (selected || changed) {
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = selected ? "#ffffff" : "#22c55e";
        ctx.stroke();
      }
      if (nodes.length <= 90 || selected || ui.graphState.scale >= 1.5 || n.kind === "mixin" || n.kind === "project") {
        ctx.fillStyle = textColor;
        ctx.font = selected ? "bold 11px system-ui, sans-serif" : "10px system-ui, sans-serif";
        ctx.fillText(String(n.label).slice(0, 26), p.x + r + 4, p.y + 3);
      }
    }
    ctx.restore();
  }

  // ---------- VIEW 3: MODULES & TREE ----------
  function renderModulesView(pane, filtered) {
    const mods = store.channels.modules || {};
    const mSum = mods.summary || {};
    const hotspots = mods.hotspots || [];

    const treeItems = filtered.filter((o) => o.path && (o.plane === "code" || o.plane === "authority" || o.plane === "mixins"));
    const rootTree = { name: "/", dirs: new Map(), files: [] };
    for (const item of treeItems) {
      const parts = String(item.path).split("/").filter(Boolean);
      let cur = rootTree;
      for (let i = 0; i < parts.length - 1; i++) {
        const seg = parts[i];
        if (!cur.dirs.has(seg)) cur.dirs.set(seg, { name: seg, full: parts.slice(0, i + 1).join("/"), dirs: new Map(), files: [] });
        cur = cur.dirs.get(seg);
      }
      cur.files.push(item);
    }

    function renderDir(node, depth) {
      const frag = el("div", { class: depth > 0 ? "tree-node" : "" });
      const dirEntries = Array.from(node.dirs.values()).sort((a, b) => a.name.localeCompare(b.name));
      for (const dir of dirEntries) {
        const open = ui.expandedDirs.has(dir.full) || depth === 0;
        const header = el("div", {
          class: "tree-dir",
          onClick: () => {
            if (ui.expandedDirs.has(dir.full)) ui.expandedDirs.delete(dir.full);
            else ui.expandedDirs.add(dir.full);
            renderAll();
          },
        }, [
          el("span", { text: open ? "▾" : "▸" }),
          el("span", { text: dir.name }),
          el("span", { class: "muted", style: { fontSize: "11px" }, text: `(${countTreeFiles(dir)})` }),
        ]);
        frag.appendChild(header);
        if (open) frag.appendChild(renderDir(dir, depth + 1));
      }
      for (const f of node.files.sort((a, b) => a.path.localeCompare(b.path))) {
        frag.appendChild(
          el("div", {
            class: `tree-leaf${ui.selectedId === f.id ? " selected" : ""}`,
            onClick: () => selectObject(f.id),
          }, [
            el("span", { class: "chip-dot", style: { background: kindColor(f.kind) } }),
            el("span", { text: f.path.split("/").pop() || f.label }),
            el("span", { class: "pill pill-muted", text: f.kind }),
            f.blastRatio >= 0.25
              ? el("span", { class: "pill pill-err", text: `blast ${(f.blastRatio * 100).toFixed(0)}%` })
              : f.blastRatio > 0
                ? el("span", { class: "pill pill-warn", text: `blast ${(f.blastRatio * 100).toFixed(1)}%` })
                : null,
          ])
        );
      }
      return frag;
    }

    function countTreeFiles(node) {
      let total = node.files.length;
      for (const d of node.dirs.values()) total += countTreeFiles(d);
      return total;
    }

    const hotCard = el("div", { class: "card" }, [
      el("div", { class: "card-title" }, [
        el("span", { text: "Top Test-Impact Blast-Radius Hotspots" }),
        el("span", { class: "pill pill-warn", text: `${mSum.indexed_test_modules || 0} indexed tests` }),
      ]),
    ]);
    if (hotspots.length) {
      const list = el("div", { class: "bar-list" });
      for (const h of hotspots.slice(0, 15)) {
        list.appendChild(
          el("div", { class: "bar-row", onClick: () => selectObject(h.id) }, [
            el("code", { text: h.path }),
            el("div", { class: "bar-track" }, [
              el("div", {
                class: "bar-fill",
                style: {
                  width: `${Math.min(100, (h.test_blast_ratio || 0) * 100)}%`,
                  background: h.test_blast_ratio >= 0.5 ? "#ef4444" : h.test_blast_ratio >= 0.25 ? "#f59e0b" : "#38bdf8",
                },
              }),
            ]),
            el("strong", { text: `${h.test_blast_count} (${(h.test_blast_ratio * 100).toFixed(1)}%)` }),
          ])
        );
      }
      hotCard.appendChild(list);
    } else {
      hotCard.appendChild(el("p", { class: "muted", text: "No Python import blast-radius data indexed." }));
    }

    pane.appendChild(
      el("div", { class: "grid-2" }, [
        el("div", { class: "card" }, [
          el("div", { class: "card-title" }, [
            el("span", { text: "Repository & Code Module Tree" }),
            el("span", { class: "muted", style: { fontSize: "12px" }, text: `${treeItems.length} files` }),
          ]),
          treeItems.length ? renderDir(rootTree, 0) : el("p", { class: "muted", text: "No files match active filters." }),
        ]),
        hotCard,
      ])
    );
  }

  // ---------- VIEW 4: BUILD & TEST CACHE ----------
  function renderCacheView(pane) {
    const cache = store.channels.cache || {};
    const runs = store.channels.runs || {};
    const pin = cache.test_pin_cache || {};
    const ver = cache.verification || {};

    pane.appendChild(
      el("div", { class: "kpi-grid" }, [
        kpiCard("Cached Test Pins", String(pin.cached_count || 0), `of ${pin.total_test_modules || 0} test modules (${Math.round((pin.coverage_ratio || 0) * 100)}%)`, pin.corrupt ? "#ef4444" : "#22c55e"),
        kpiCard("Verification Gates", ver.ok === true ? "ALL PASS" : ver.ok === false ? "FAILED" : "N/A", `${(ver.gates || []).length} gates checked`, ver.ok === false ? "#ef4444" : "#22c55e"),
        kpiCard("Evidence Runs", String((runs.runs || []).length), `${(runs.summary || {}).running_runs || 0} running · ${(runs.summary || {}).failed_runs || 0} failed`),
        kpiCard("Build Artifacts", String((cache.artifacts || []).length), "Tracked under OBJ_DIR"),
      ])
    );

    // Verification gates + Runs
    const gateCard = el("div", { class: "card" }, [
      el("div", { class: "card-title", text: "Verification Gates & Component Locks" }),
    ]);
    if (ver.gates && ver.gates.length) {
      for (const g of ver.gates) {
        gateCard.appendChild(
          el("div", { class: "event-item" }, [
            el("span", { class: `pill ${g.state === "pass" ? "pill-ok" : g.state === "fail" ? "pill-err" : "pill-muted"}`, text: g.state }),
            el("strong", { text: g.gate }),
            el("span", { class: "muted", text: g.summary || "" }),
          ])
        );
      }
    } else {
      gateCard.appendChild(el("p", { class: "muted", text: ver.error || "Verification gate data unavailable." }));
    }

    const runsCard = el("div", { class: "card" }, [
      el("div", { class: "card-title", text: "Active & Historical Evidence Runs" }),
    ]);
    const runList = runs.runs || [];
    if (runList.length) {
      for (const r of runList.slice(0, 15)) {
        runsCard.appendChild(
          el("button", {
            type: "button",
            class: "rel-link",
            onClick: () => {
              ui.selectedRunId = r.run_id;
              selectObject(r.id);
              renderAll();
            },
          }, [
            el("span", {
              class: `pill ${r.state === "passed" ? "pill-ok" : r.state === "failed" ? "pill-err" : r.state === "running" ? "pill-running" : "pill-muted"}`,
              text: r.state,
            }),
            ` ${r.operation} · ${r.run_id} (${r.node_count} nodes)`,
          ])
        );
      }
    } else {
      runsCard.appendChild(el("p", { class: "muted", text: "No evidence-ledger runs found under OBJ_DIR/evidence/." }));
    }

    pane.appendChild(el("div", { class: "grid-2" }, [gateCard, runsCard]));

    // Selected run steps if any
    const activeRun = runList.find((r) => r.run_id === ui.selectedRunId) || runList[0];
    if (activeRun && Array.isArray(activeRun.nodes) && activeRun.nodes.length) {
      const tbl = el("table");
      tbl.appendChild(el("thead", {}, [el("tr", {}, ["Node", "Operation", "State", "Started", "Ended", "Error"].map((h) => el("th", { text: h })))]));
      const tbody = el("tbody");
      for (const n of activeRun.nodes) {
        tbody.appendChild(
          el("tr", {}, [
            el("td", {}, [el("code", { text: n.node_id || "" })]),
            el("td", { text: n.operation || n.path || "" }),
            el("td", {}, [el("span", { class: `pill ${n.state === "passed" ? "pill-ok" : n.state === "failed" ? "pill-err" : n.state === "running" ? "pill-running" : "pill-muted"}`, text: n.state || "" })]),
            el("td", { text: n.started_at || "—" }),
            el("td", { text: n.ended_at || "—" }),
            el("td", { text: n.error ? (n.error.message || n.error.code || JSON.stringify(n.error)) : "" }),
          ])
        );
      }
      tbl.appendChild(tbody);
      pane.appendChild(
        el("div", { class: "card", style: { marginBottom: "14px" } }, [
          el("div", { class: "card-title", text: `Run Steps: ${activeRun.operation} (${activeRun.run_id})` }),
          el("div", { class: "tbl-wrap" }, [tbl]),
        ])
      );
    }

    // TestPinCache table + Build artifacts
    const pinCard = el("div", { class: "card" }, [
      el("div", { class: "card-title" }, [
        el("span", { text: `TestPinCache Entries (${(pin.entries || []).length})` }),
        el("code", { class: "muted", text: pin.path || "" }),
      ]),
    ]);
    if (pin.entries && pin.entries.length) {
      const ptbl = el("table");
      ptbl.appendChild(el("thead", {}, [el("tr", {}, ["Test Module", "Pin Digest", "Passed At"].map((h) => el("th", { text: h })))]));
      const ptbody = el("tbody");
      for (const entry of pin.entries.slice(0, 200)) {
        ptbody.appendChild(
          el("tr", { onClick: () => selectObject(entry.id) }, [
            el("td", {}, [el("code", { text: entry.test_module })]),
            el("td", {}, [el("code", { text: String(entry.pin_digest || "").slice(0, 24) })]),
            el("td", { text: entry.passed_at || "—" }),
          ])
        );
      }
      ptbl.appendChild(ptbody);
      pinCard.appendChild(el("div", { class: "tbl-wrap" }, [ptbl]));
    } else {
      pinCard.appendChild(el("p", { class: "muted", text: "TestPinCache is empty or absent. Run tests with pin caching enabled to populate." }));
    }

    const artCard = el("div", { class: "card" }, [
      el("div", { class: "card-title", text: `Build Artifacts (${(cache.artifacts || []).length})` }),
    ]);
    if (cache.artifacts && cache.artifacts.length) {
      const atbl = el("table");
      atbl.appendChild(el("thead", {}, [el("tr", {}, ["Artifact Path", "Kind", "Size", "Modified"].map((h) => el("th", { text: h })))]));
      const atbody = el("tbody");
      for (const a of cache.artifacts) {
        atbody.appendChild(
          el("tr", {}, [
            el("td", {}, [el("code", { text: a.path })]),
            el("td", {}, [el("span", { class: "pill pill-muted", text: a.kind })]),
            el("td", { text: fmtBytes(a.bytes) }),
            el("td", { text: a.modified_at }),
          ])
        );
      }
      atbl.appendChild(atbody);
      artCard.appendChild(el("div", { class: "tbl-wrap" }, [atbl]));
    } else {
      artCard.appendChild(el("p", { class: "muted", text: "No build artifacts indexed in OBJ_DIR yet." }));
    }

    pane.appendChild(el("div", { class: "grid-2" }, [pinCard, artCard]));
  }

  // ---------- VIEW 5: PERFORMANCE & BOTTLENECKS ----------
  function renderPerfView(pane) {
    const perf = store.channels.perf || {};
    const attr = perf.attribution || {};
    const stages = perf.stage_stats || [];
    const bottles = perf.bottlenecks || [];

    const totalMs = Math.max(1, (perf.summary || {}).total_duration_ms || 0);
    const attrBars = el("div", { class: "bar-list" });
    for (const [bucket, label, color] of [
      ["litai-control-plane", "LitAI Control Plane", "#38bdf8"],
      ["toolchain-build-test", "Toolchain / Build / Test", "#22c55e"],
      ["release-ci-infra", "Release / Worker / CI Infra", "#f59e0b"],
    ]) {
      const info = attr[bucket] || { total_ms: 0, count: 0 };
      attrBars.appendChild(
        el("div", { class: "bar-row" }, [
          el("span", { text: `${label} (${info.count})` }),
          el("div", { class: "bar-track" }, [
            el("div", { class: "bar-fill", style: { width: `${(info.total_ms / totalMs) * 100}%`, background: color } }),
          ]),
          el("strong", { text: fmtMs(info.total_ms) }),
        ])
      );
    }

    const stageBars = el("div", { class: "bar-list" });
    const maxStageMs = Math.max(1, ...stages.map((s) => s.total_ms || 0));
    for (const st of stages.slice(0, 15)) {
      stageBars.appendChild(
        el("div", { class: "bar-row" }, [
          el("code", { text: st.stage }),
          el("div", { class: "bar-track" }, [
            el("div", {
              class: "bar-fill",
              style: {
                width: `${(st.total_ms / maxStageMs) * 100}%`,
                background: st.fail_count > 0 ? "#ef4444" : "#a855f7",
              },
            }),
          ]),
          el("span", { text: `${fmtMs(st.total_ms)} (max ${fmtMs(st.max_ms)}, ${st.count}x)` }),
        ])
      );
    }

    pane.appendChild(
      el("div", { class: "grid-2" }, [
        el("div", { class: "card" }, [
          el("div", { class: "card-title", text: "Time Attribution Buckets (ADR 0089)" }),
          attrBars,
        ]),
        el("div", { class: "card" }, [
          el("div", { class: "card-title", text: "Slowest Stages by Cumulative Duration" }),
          stageBars.childNodes.length ? stageBars : el("p", { class: "muted", text: "No performance spans recorded yet." }),
        ]),
      ])
    );

    const bottleCard = el("div", { class: "card", style: { marginBottom: "14px" } }, [
      el("div", { class: "card-title", text: `Continuous Bottleneck & Release-Build Assessment (${bottles.length})` }),
    ]);
    if (bottles.length) {
      for (const b of bottles) bottleCard.appendChild(renderFindingCard(b));
    } else {
      bottleCard.appendChild(el("p", { class: "muted", text: "No bottlenecks detected from current spans, caches, or module graph." }));
    }
    pane.appendChild(bottleCard);

    if (stages.length) {
      const tbl = el("table");
      tbl.appendChild(el("thead", {}, [el("tr", {}, ["Stage", "Bucket", "Count", "Fails", "p50", "p95", "Max", "Total"].map((h) => el("th", { text: h })))]));
      const tbody = el("tbody");
      for (const st of stages) {
        tbody.appendChild(
          el("tr", {}, [
            el("td", {}, [el("code", { text: st.stage })]),
            el("td", { text: st.bucket }),
            el("td", { text: String(st.count) }),
            el("td", { text: String(st.fail_count) }),
            el("td", { text: fmtMs(st.p50_ms) }),
            el("td", { text: fmtMs(st.p95_ms) }),
            el("td", { text: fmtMs(st.max_ms) }),
            el("td", {}, [el("strong", { text: fmtMs(st.total_ms) })]),
          ])
        );
      }
      tbl.appendChild(tbody);
      pane.appendChild(
        el("div", { class: "card" }, [
          el("div", { class: "card-title", text: "All Recorded Stage Statistics" }),
          el("div", { class: "tbl-wrap" }, [tbl]),
        ])
      );
    }
  }

  // ---------- VIEW 6: LIVE ACTIVITY ----------
  function renderActivityView(pane) {
    const ev = (store.channels.events && store.channels.events.events) || [];
    const card = el("div", { class: "card" }, [
      el("div", { class: "card-title" }, [
        el("span", { text: `Live Repository Mutation Stream (${ev.length} events)` }),
        el("button", {
          type: "button",
          class: "btn btn-sm",
          text: "Clear Live Highlights",
          onClick: () => { store.changedIds.clear(); renderAll(); },
        }),
      ]),
    ]);
    if (ev.length) {
      for (const item of [...ev].reverse()) card.appendChild(renderEventRow(item));
    } else {
      card.appendChild(el("p", { class: "muted", text: "No live events recorded yet." }));
    }
    pane.appendChild(card);
  }

  // ---------- VIEW 7: CATALOG TABLE ----------
  function renderCatalogView(pane, filtered) {
    const sorted = [...filtered].sort((a, b) => {
      const av = String(a[ui.sortCol] || "");
      const bv = String(b[ui.sortCol] || "");
      return ui.sortAsc ? av.localeCompare(bv) : bv.localeCompare(av);
    });

    const exportJson = () => {
      const blob = new Blob([JSON.stringify(sorted, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: "litai-observability-filtered.json" });
      a.click();
      URL.revokeObjectURL(url);
    };
    const exportCsv = () => {
      const rows = [["id", "kind", "plane", "status", "label", "path", "metrics"]];
      for (const o of sorted) {
        rows.push([o.id, o.kind, o.plane, o.status, o.label, o.path, o.metrics].map((v) => `"${String(v || "").replace(/"/g, '""')}"`));
      }
      const blob = new Blob([rows.map((r) => r.join(",")).join("\n")], { type: "text/csv" });
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: "litai-observability-filtered.csv" });
      a.click();
      URL.revokeObjectURL(url);
    };

    const tbl = el("table");
    const cols = [
      ["kind", "Kind"],
      ["label", "Label"],
      ["plane", "Plane"],
      ["status", "Status"],
      ["path", "Path / Target"],
      ["metrics", "Metrics / Details"],
    ];
    tbl.appendChild(
      el("thead", {}, [
        el(
          "tr",
          {},
          cols.map(([key, label]) =>
            el("th", {
              text: `${label}${ui.sortCol === key ? (ui.sortAsc ? " ▲" : " ▼") : ""}`,
              onClick: () => {
                if (ui.sortCol === key) ui.sortAsc = !ui.sortAsc;
                else { ui.sortCol = key; ui.sortAsc = true; }
                renderAll();
              },
            })
          )
        ),
      ])
    );
    const tbody = el("tbody");
    for (const o of sorted.slice(0, 500)) {
      tbody.appendChild(
        el("tr", {
          class: `${ui.selectedId === o.id ? "selected" : ""}${store.changedIds.has(o.id) ? " live-flash" : ""}`,
          onClick: () => selectObject(o.id),
        }, [
          el("td", {}, [el("span", { class: "pill", style: { borderColor: kindColor(o.kind), color: kindColor(o.kind) }, text: o.kind })]),
          el("td", { text: o.label }),
          el("td", { text: o.plane }),
          el("td", {}, [el("span", { class: `pill ${o.status === "problem" ? "pill-err" : o.status === "running" ? "pill-running" : o.status === "shadowed" || o.status === "hotspot" ? "pill-warn" : "pill-ok"}`, text: o.status })]),
          el("td", {}, [el("code", { text: o.path })]),
          el("td", { text: o.metrics }),
        ])
      );
    }
    tbl.appendChild(tbody);

    pane.appendChild(
      el("div", { class: "card" }, [
        el("div", { class: "card-title" }, [
          el("span", { text: `Unified Object Catalog (${sorted.length} shown${sorted.length > 500 ? ", first 500 rendered" : ""})` }),
          el("div", { class: "live-controls" }, [
            el("button", { type: "button", class: "btn btn-sm", text: "Export JSON", onClick: exportJson }),
            el("button", { type: "button", class: "btn btn-sm", text: "Export CSV", onClick: exportCsv }),
          ]),
        ]),
        el("div", { class: "tbl-wrap" }, [tbl]),
      ])
    );
  }

  function switchView(viewName) {
    ui.view = viewName;
    for (const btn of document.querySelectorAll(".tab")) {
      btn.classList.toggle("active", btn.getAttribute("data-view") === viewName);
    }
    saveHash();
    renderAll();
  }

  function renderAll() {
    syncHeader();
    renderFilterChips();
    const filtered = filteredObjects();
    document.getElementById("flt-count").textContent = `${filtered.length} / ${store.objects.length} objects`;

    const pane = document.getElementById("main-pane");
    clear(pane);
    if (ui.view === "overview") renderOverview(pane, filtered);
    else if (ui.view === "graph") renderGraphView(pane, filtered);
    else if (ui.view === "modules") renderModulesView(pane, filtered);
    else if (ui.view === "cache") renderCacheView(pane);
    else if (ui.view === "perf") renderPerfView(pane);
    else if (ui.view === "activity") renderActivityView(pane);
    else if (ui.view === "catalog") renderCatalogView(pane, filtered);
    renderInspector();
  }

  function saveHash() {
    const params = new URLSearchParams();
    params.set("v", ui.view);
    if (ui.plane !== "all") params.set("p", ui.plane);
    if (ui.status !== "all") params.set("s", ui.status);
    if (ui.search) params.set("q", ui.search);
    if (ui.enabledKinds.size !== Object.keys(KIND_COLORS).length) {
      params.set("k", [...ui.enabledKinds].join(","));
    }
    if (ui.enabledEdges.size !== Object.keys(EDGE_COLORS).length) {
      params.set("e", [...ui.enabledEdges].join(","));
    }
    if (ui.selectedId) params.set("o", ui.selectedId);
    try {
      history.replaceState(null, "", `#${params.toString()}`);
    } catch (_) {}
  }

  function loadHash() {
    const raw = (location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    const view = params.get("v") || params.get("view");
    const plane = params.get("p") || params.get("plane");
    const status = params.get("s") || params.get("status");
    const search = params.get("q") || params.get("search");
    if (document.querySelector(`[data-view="${CSS.escape(view || "")}"]`)) ui.view = view;
    if (plane) ui.plane = plane;
    if (status) ui.status = status;
    if (search) ui.search = search;
    if (params.has("k")) {
      ui.enabledKinds = new Set(params.get("k").split(",").filter((kind) => Object.hasOwn(KIND_COLORS, kind)));
    }
    if (params.has("e")) {
      ui.enabledEdges = new Set(params.get("e").split(",").filter((kind) => Object.hasOwn(EDGE_COLORS, kind)));
    }
    ui.selectedId = params.get("o");
  }

  // ---------- ZERO-CORS FILE:// LIVE SHARD LOADER ----------
  const inflight = new Map();

  function shardVersion(entry) {
    return entry ? `${entry.seq}:${entry.digest}` : undefined;
  }

  function reloadShard(channel) {
    if (inflight.has(channel)) return;
    inflight.set(channel, shardVersion(store.channels.state?.channels?.[channel]));
    const script = document.createElement("script");
    script.src = `site/data/${channel}.js?t=${Date.now()}`;
    script.async = true;
    const done = () => {
      inflight.delete(channel);
      if (script.parentNode) script.parentNode.removeChild(script);
    };
    script.onload = done;
    script.onerror = done;
    document.head.appendChild(script);
  }

  let renderScheduled = false;
  function scheduleRender() {
    if (renderScheduled) return;
    renderScheduled = true;
    requestAnimationFrame(() => {
      renderScheduled = false;
      rebuildUniverse();
      renderAll();
    });
  }

  window.__LITAI_SITE_PUSH__ = (channel, payload) => {
    if (!channel || !payload || typeof payload !== "object") return;
    store.channels[channel] = payload;
    if (channel === "state") {
      for (const [name, meta] of Object.entries(payload.channels || {})) {
        if (!CHANNELS.includes(name) || name === "state") continue;
        if (shardVersion(meta) !== store.loadedVersions[name] && document.readyState !== "loading") {
          reloadShard(name);
        }
      }
    } else {
      store.loadedVersions[channel] = inflight.has(channel)
        ? inflight.get(channel)
        : shardVersion(store.channels.state?.channels?.[channel]);
    }
    if (document.readyState !== "loading") {
      if (channel === "state") syncHeader();
      else scheduleRender();
    }
  };

  function configurePolling() {
    if (ui.pollTimer) {
      clearInterval(ui.pollTimer);
      ui.pollTimer = null;
    }
    const badge = document.getElementById("live-indicator");
    const statusText = document.getElementById("live-status-text");
    if (ui.pollMs > 0) {
      badge.classList.remove("paused");
      statusText.textContent = "LIVE";
      ui.pollTimer = setInterval(() => reloadShard("state"), ui.pollMs);
    } else {
      badge.classList.add("paused");
      statusText.textContent = "PAUSED";
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    loadHash();
    document.getElementById("flt-search").value = ui.search;
    document.getElementById("flt-plane").value = ui.plane;
    document.getElementById("flt-status").value = ui.status;
    for (const btn of document.querySelectorAll(".tab")) {
      btn.classList.toggle("active", btn.getAttribute("data-view") === ui.view);
      btn.addEventListener("click", () => switchView(btn.getAttribute("data-view")));
    }
    document.getElementById("flt-search").addEventListener("input", (e) => {
      ui.search = e.target.value;
      saveHash();
      renderAll();
    });
    document.getElementById("flt-plane").addEventListener("change", (e) => {
      ui.plane = e.target.value;
      saveHash();
      renderAll();
    });
    document.getElementById("flt-status").addEventListener("change", (e) => {
      ui.status = e.target.value;
      saveHash();
      renderAll();
    });
    document.getElementById("btn-kinds-all").addEventListener("click", () => {
      ui.enabledKinds = new Set(Object.keys(KIND_COLORS));
      saveHash();
      renderAll();
    });
    document.getElementById("btn-kinds-none").addEventListener("click", () => {
      ui.enabledKinds.clear();
      saveHash();
      renderAll();
    });
    document.getElementById("btn-reset-filters").addEventListener("click", () => {
      ui.search = "";
      ui.plane = "all";
      ui.status = "all";
      ui.enabledKinds = new Set(Object.keys(KIND_COLORS));
      ui.enabledEdges = new Set(Object.keys(EDGE_COLORS));
      document.getElementById("flt-search").value = "";
      document.getElementById("flt-plane").value = "all";
      document.getElementById("flt-status").value = "all";
      saveHash();
      renderAll();
    });
    document.getElementById("insp-close").addEventListener("click", () => selectObject(null));
    window.addEventListener("mouseup", () => { ui.graphState.dragging = false; });
    document.getElementById("poll-interval").addEventListener("change", (e) => {
      ui.pollMs = Number(e.target.value) || 0;
      configurePolling();
    });
    document.getElementById("btn-refresh").addEventListener("click", () => {
      for (const ch of CHANNELS) reloadShard(ch);
    });
    document.getElementById("btn-theme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
      if (ui.view === "graph") drawGraph();
    });

    configurePolling();
    rebuildUniverse();
    renderAll();
  });
})();
""".lstrip()
