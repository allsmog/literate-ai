# ADR 0092: Link Generated Source to Specification Headings with `@ref`

- Status: Proposed
- Date: 2026-12-27
- Decision owners: literate-ai maintainers
- Roadmap: pending maintainer acceptance and planning
- Governance: [ADR 0006](0006-significant-feature-request-governance.md)
- Issue: [#776](https://github.com/jordanhubbard/literate-ai/issues/776)

## Context

Generated source can link to specifications through `litai:spec PATH:LINE [kind]`
comments. Inserting text before a requirement can leave its old line number
pointing at unrelated content. The generation prompt asks for anchors only under
`--debug`. The scanner records the path and line without checking that they exist,
and an absent or empty map never fails the lifecycle. Its source suffix list also
omits Swift, Elixir, and Zig.

In the small replay reported in issue #776, 17 of 19 heading references still pointed
to the intended requirement after edits, compared with 6 of 19 line anchors. The
replay covered 12 file edits across three commits in `components/` and `samples/`.
These observations describe stability under those edits. They provide no token
savings estimate, and emitting references adds output tokens.

## Proposed decision

Supersede `litai:spec` with the repository-path form of the
[Linked Literate Programming](https://github.com/ccheever/llp) comment grammar.
Literate AI would continue to use its existing specification providers, authority
rules, and lifecycle. Only the comment grammar comes from LLP.

```text
@ref path#heading [relation] — gloss
```

Place each reference in a native source comment next to the public entry point,
behavior, or test it describes. `path` is a repository-relative POSIX path in the
selected specification corpus, and `heading` is the Markdown heading slug. The
bracketed relation and the em dash with a short gloss are optional. For example,
a Go implementation could use this reference.

```go
// @ref components/money-calculation/component.md#requirement-exact-integer-discount-calculation [implements] — Calculate discounts with integer arithmetic
```

Resolve each target against the same specification snapshot supplied to generation.
Accept a reference only when its path identifies an artifact in that snapshot and
its slug identifies one heading in the artifact. Report malformed references,
out-of-scope paths, missing headings, and ambiguous headings at the generated
source location. Include `.swift`, `.ex`, `.exs`, and `.zig` alongside the existing
source suffixes.

Apply `--ref-policy` during generated-source admission, including cached source
reused by the lifecycle. The policy is independent of `--debug`.

| Policy | Generation and admission |
| --- | --- |
| `off` | Omit the reference prompt and skip reference validation. |
| `check` (default) | Request references and fail on malformed or unresolved references. Allow a generated Component to have zero references. |
| `require` | Apply `check` and require at least one valid reference per generated Component in scope. |

A resolved reference shows that the link exists. The relation and gloss are author
annotations. Behavior still requires the existing build, test, and independent
acceptance evidence.

## Consequences

Headings survive edits above a requirement that would shift its line number. Renamed
or removed headings still require link updates, and an unchanged heading can cover
changed behavior. The default permits existing generated trees to pass with zero
references. Legacy `litai:spec` comments would not satisfy `require`.

If maintainers accept the proposal, the planning cycle should settle heading slug
normalization, migration for consumers of `spec-map.json` and the debug helper, and
the qualification fixtures for policy modes and supported comment syntaxes. ADR
0006 calls for that planning cycle and roadmap entry before implementation.
