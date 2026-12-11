# ADR 0086: Preserve Reviewed Immutable Source Assets Through Promotion

- Status: Accepted
- Date: 2026-12-10
- Decision owners: framework maintainers and the directing operator
- Issue: [#363](https://github.com/jordanhubbard/literate-ai/issues/363)
- Governance: [ADR 0006](0006-significant-feature-request-governance.md)

## Context

Ordinary source review previously discarded any `assets` field on a Component
graph node. Reviewing an asset-free graph, a graph with a valid
`ComponentAssetSelector`, and a graph with a mutated SHA-256 pin produced
identical graph and review identities, and project promotion emitted no asset
declaration into `component.md` or `component.lock.json`.

General Component authoring already provides typed `ComponentAssetSelector`
declarations, exact lock resolution (`ResolvedComponentAsset`), metadata-only
coding-agent segments (`LOCAL_ASSET_METADATA`), and immutable byte overlays
(`AuthoredBinaryAsset`). Source promotion must connect reviewed source-backed
immutable assets to those existing owners while preserving exact source custody
and keeping release implementation authority with the source baseline until
regenerative qualification passes.

The directing operator approved this source-backed immutable asset design prior
to implementation under [ADR 0006](0006-significant-feature-request-governance.md).

## Decision

### Reviewable source assets

Add an optional, canonically ordered `assets` tuple to `ComponentGraphNodeDraft`,
typed as `tuple[ComponentAssetSelector, ...] = field(default=(), metadata={"omit_empty": True})`.
Each selector carries `asset_id`, baseline-relative `source`, assembled runtime
`path`, `role`, `media_type`, and exact SHA-256 `pin`. In the source-derived
route, every selector MUST declare an exact SHA-256 pin and a plain
baseline-relative source path present in the accepted source inventory. Shared
or remote URI selectors continue to use the authored Component route and are
rejected here.

When `assets` is empty, it is omitted from canonical serialization and wire
output so existing asset-free graph identities and legacy v2 wire formats remain
byte-for-byte unchanged. Non-empty asset selectors participate in both graph
identity and signed review identity. Wire decoding (`component_graph_from_wire`)
validates the exact allowed field set and fails visibly on unknown or malformed
fields rather than silently dropping them. Duplicate asset IDs, ambiguous source
paths, unsafe control-directory segments (`.git`, `.literate`, `.codegraph`,
`provenance`), overlapping assembled runtime paths, and runtime-path collisions
with reviewed entrypoints fail closed with named errors.

Review (`spec review`) and acceptance (`spec accept`) validate every selector
against the exact accepted source inventory for the graph's `source_snapshot_id`.
Missing files, changed bytes, mismatched pins, symbolic links, and sensitive
classifications fail before any accepted set or promoted project directory is
written.

### Normal promotion custody and provenance

During `spec accept`, freeze exact reviewed asset bytes from the verified source
snapshot into the staged accepted set before publication, then materialize them
into each owning Component's `assets/<asset_id>` path through
`SourcePromotionMaterializer` using a dedicated `authored-asset`
(`PromotionInputKind.AUTHORED_ASSET`) input kind. Revalidate every byte against
its pin and refuse path collisions before publishing the staged project.

Materialize `ComponentAuthoring.assets` with the Component-relative custody path
`assets/<asset_id>` while preserving the reviewed runtime `path`, `role`,
`media_type`, and exact SHA-256 `pin`. Record provenance-bound
`authored_asset_bindings` in `urn:literate-ai:schema:v4:source-promotion-provenance`
(projects without reviewed assets continue emitting `v3` provenance unchanged).
`assess_source_exclusion` verifies that every `authored-asset` audit entry has
an exact provenance binding matching the non-sensitive source inventory entry
(path, SHA-256 digest, and byte count) while continuing to reject any overlap
between implementation inputs and the source baseline.

Lock resolution, metadata-only generation context (`LOCAL_ASSET_METADATA`),
immutable overlay assembly (`AuthoredBinaryAsset`), admission, and cache reuse
continue to flow through the existing Component lock and execution planning
owners without creating a separate asset cache or second promotion transaction.

### Authority and compatibility boundaries

- Promoting a Component with reviewed immutable assets records intent authority
  only (`derived-source-retained`); release implementation authority remains
  with the source baseline until ordinary regenerative qualification passes.
- Asset payloads remain out of coding-agent text prompts (metadata-only
  projection only).
- Existing byte, classification, source-authority, sandbox, qualification, and
  publication gates remain in force without relaxation.

## Consequences

- Source-derived data-backed libraries can faithfully carry reviewed immutable
  inputs through `spec review`, `spec accept`, `component.md`, lock resolution,
  metadata-only generation, and immutable overlays without asking coding agents
  to recreate static data.
- Changing, adding, or dropping any reviewed asset or pin changes graph and
  review identities and invalidates signed reviews before promotion writes.
- Asset-free graphs, legacy v2/v3 wire documents, and v3 promotion provenance
  retain their exact historical identities and compatibility.
