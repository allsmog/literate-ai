# ADR 0068: Review exact source for local static intake

- Status: Accepted
- Date: 2026-12-10
- Decision owners: Jordan Hubbard (directing user) and literate-ai maintainers
- Roadmap: 1.5.0 ([Issue #368](https://github.com/jordanhubbard/literate-ai/issues/368))
- Issue: [#368](https://github.com/jordanhubbard/literate-ai/issues/368)

## Context

Default inventory conservatively excludes credential-shaped JavaScript and
TypeScript content. A variable-backed `clientSecret` property
(`env.PROVIDER_CLIENT_SECRET`) and an explicitly public fixed local-test value
(`"public-local-fixture"`) both reproduce that exclusion. A property-name
control (`credential`) derives successfully without a review. Input source is
never executed and no model is called.

A directly authored library with a valid ordinary lock is separately refused by
`spec qualify` with `qualification.authority_projection_required`. Qualification
requires accepted source-promotion evidence; direct Component authoring cannot
supply this evidence. The original source, conservative inventory, origin
attestation, contract drafts and independent verifier must remain preserved.

The current inventory identity includes classification. Changing a `sensitive`
entry to `source` would change the snapshot and break origin and qualification
bindings. A permitted analysis view must preserve the canonical inventory.

Current source result bundles write version 5. Ordinary promotion provenance
writes version 3 (and asset-bearing promotion provenance uses version 4).
Readers accept prior frozen versions with exact closed field sets that reject
undeclared additions. The forward generation allowlist excludes the provenance
subtree and accepts only specifications, Component intent, reviewed Flavors,
forward skills, workflow, routing and project configuration. These properties
must remain true.

## Decision

Add an explicit signed permission for local static analysis of exact reviewed
files, accepted by directing user Jordan Hubbard for `1.5.0` on `2026-12-10`.
Preserve the default classifier and original inventory. Scope the first
implementation to JavaScript and TypeScript source files and the local static
translator. Keep normal signed specification review, explicit policy opt-in when
selected, source promotion and regenerative qualification mandatory.

### Review record and commands

Add a typed `literate-ai/source-static-intake-review@1` record with a distinct
signing purpose (`local-static-intake`). It contains the original inventory
identity, verified origin-attestation identity, an explicit sorted file set with
exact SHA-256 content identities, byte counts, languages, original
classifications and review reasons, reviewer actor, review authority, review
reason, and HMAC-SHA256 signature metadata. It contains no source excerpt,
credential value, private command, glob or filesystem root.

The named reviewer attests that every selected file is credential-free code and
that any fixed local-test value is deliberately public. The record explicitly
binds `human` or `authorized-policy` review authority. Human review remains the
default. Policy review requires an explicit non-empty actor and authority
selector and separate caller opt-in (`--allow-authorized-policy-intake`) at
derivation, acceptance and qualification; a record never grants its own
permission. An authorized-policy review never represents operator security
acceptance. The tool verifies identities, custody and hard-denied credential
material; it does not infer that arbitrary credential literals are public from
their spelling. Default exclusion remains in force without a valid review. The
reviewer must never approve actual credential material. Hard-denied private keys,
well-known live secret tokens, credential-bearing URLs, sensitive filenames and
unsupported classes remain refused even if a reviewer tries to include them.
The granted operation stays local static analysis with no model egress.

Use two CLI stages:

1. `spec intake plan SOURCE --file PATH ... --attestation ATTESTATION --trust-key KEY`
   creates a read-only plan (`literate-ai/source-static-intake-plan@1`). It
   reports paths, classifications, content identities, review scope and blocking
   conditions without printing sensitive matches.
2. `spec intake approve PLAN --source SOURCE --attestation ATTESTATION --actor ACTOR --reason REASON --key KEY --acknowledge --expect-plan ID --output REVIEW`
   recomputes the exact plan, verifies origin and writes the signed record
   atomically and exclusively to a new regular file outside the source tree.

Use the same trusted local key authority as the origin attestation in the
initial implementation. The trust root comes from the caller's key argument, not
from the review record. Reuse canonical identity and signing primitives with
domain separation from source attestations and specification reviews.

An explicit set of 1 to 32 ordinary relative POSIX source paths is supported.
Reject duplicates, case-colliding paths, absolute paths, Windows drive paths,
traversal, globs, undeclared files, unsupported languages and stale identities.
Typed JSON readers reject duplicate keys, non-finite constants, non-UTF-8 bytes
and unknown fields; reviewer actor and reasons are bounded non-empty UTF-8
strings. The review record is limited to 64 KiB. Reviewed behavioral reads use
the existing descriptor-relative direct-file custody reader (with `O_NONBLOCK`
so FIFOs/non-regular files are refused without blocking) and the inventory's
2 MiB source-file limit. Preserve ancestor, symlink and Windows reparse checks.
Sensitive filenames, key-file extensions, private-key material, live secret
tokens, credential-bearing URLs, binary, generated, minified, oversized and
invalid UTF-8 content remain ineligible. Repeat these hard exclusions
independently because default inventory returns `sensitive` before testing
several other classes. A sensitive classification alone must never hide another
ineligible condition. Require the file to satisfy ordinary `source`
classification once only the conservative credential-name heuristic is set
aside. Do not relabel tests, configuration, assets or documentation as runtime
source through this permission.

### Static derivation

`spec derive --intake-review REVIEW` verifies the review and original
attestation against a freshly inventoried source before admitting any excluded
file as behavioral evidence. The option is valid only for the local static
translator. Combining it with `--translator coding-cli`, `--allow-model-egress`
or `--model` is rejected.

Keep the original `SourceInventory`, policy identity, classification, file
hashes and snapshot identity unchanged in the result. An ephemeral lexical view
admits only the explicit reviewed files to existing inert static analysis and
lexical symbol collection. Other excluded files remain excluded. The view is not
an alternate inventory and is never used to compute the source identity.

Write result bundle version 6
(`literate-ai/source-to-specification-result-bundle@6`) with the exact review in
a separate typed `static_intake_review` field. The source request binds
`static_intake_review_identity` into `request_id` and records
`redaction_policy_id = "reviewed-local-static-metadata@1"` while still referring
to the original snapshot and retaining the original sensitive-path report. The
static translation record continues to have no model intelligence or journals.
Never serialize raw reviewed source or literal values into this new record or
admit them to forward generation.

### Acceptance and permanent custody

Normal `spec review` remains the specification acceptance point. `spec accept`
re-inventories the source, reverifies origin and review signatures, checks every
reviewed path and byte digest, and binds the exact review identity to the
promotion. Missing, malformed or drift-invalidated review is rejected when the
bundle declares this route. The existing source fingerprint guard remains active
through materialization.

Write review-bearing promotion provenance version 5
(`urn:literate-ai:schema:v5:source-promotion-provenance`) with an exact
`static_intake_review_reference` and a bounded private `static-intake-review.json`
sidecar. Retain the original snapshot, reviewed SpecificationSet, normal signed
intent review and generation-input audit references. Materialize no original
implementation. A review reference points to one fixed sidecar name
(`static-intake-review.json`) and its exact content identity, with no arbitrary
locator.

Derivation and acceptance verify the signature using their explicit `--trust-key`
argument. Add a public `spec qualify --intake-trust-key KEY` (and
`--allow-authorized-policy-intake` when applicable) for this reviewed route,
requiring it when the promoted source declares a static-intake review. Do not
reuse the hidden legacy qualification signing-key option. Measured qualification
verifies the review signature, exact source and hard exclusions before any
generation and again before admitting the qualification, using this explicit
operator-held key. Qualification never creates or edits a review. The permission
supplies no qualified state and expresses no execution, cache-publication or
external-write authorization.

Persist a bounded `literate-ai/source-static-intake-validation@1` record at
successful qualification. It contains the exact original source snapshot,
promotion reference, review, qualification lifecycle result and trust-key
identities, plus the fixed verified purpose. The key identity is a SHA-256
digest, never key material. Preserve it under a fixed private provenance
location (`static-intake-validations/<digest>.json`), include the review and
validation in the retained evidence archive (sorted and deduplicated before
archive encoding, with identity-conflict refusal before store creation), and add
the validation content identity to the qualified projection's existing evidence
set. Extend typed `VerifiedSourcePromotionEvidence` so the normal qualification
transition requires this exact validation for a promotion declaring a review.
Recheck source, review, promotion and key custody across the measured lifecycle;
write no validation or qualified transition after an intervening change.

Later library consumers must work without the operator's private HMAC key. They
reopen the review and validation records, validate exact schemas and identities,
and require all of the following: the current trusted qualified projection binds
the exact promotion reference; that reference binds the review; the projection's
evidence set includes the validation identity; and the validation binds that
same source, promotion, review, key identity and current qualification lifecycle
result. A missing record or mismatch fails closed through normal
source-promotion verification. Requalification or recertification must create a
fresh validation for its new qualification result rather than reusing an earlier
validation.

The review, sidecar and qualification validation remain private provenance. Add
no forward input kind for them and never admit them into declared forward
generation inputs or the generation audit tree; their qualification binding
lives in the authority projection and private evidence. Existing source-exclusion
audits continue to reject original paths and bytes, and authored public
contracts remain the generation authority.

### Compatibility

Keep frozen versions 1 through 5 of source result bundles and versions 2 and 3
(plus version 4 when immutable assets are enabled) of promotion provenance
readable through explicit legacy readers. Never reinterpret an absent review
field as a reviewed permission. Default legacy intake and qualified evidence
retain their existing behavior and identities. Only review-bearing bundles use
version 6 and review-bearing promotion uses version 5, with schema-specific
exact closed field sets. Ordinary writers retain bundle version 5 and provenance
version 3.

## Consequences and rejected alternatives

This adds an explicit operator review step and private provenance while
preserving conservative default intake. It avoids special-casing test strings,
editing application property names to evade the classifier, replacing source
identity with a sanitized copy, blanket-disabling conservative exclusions, or
manufacturing qualification projections. A general native-authored qualification
API is deferred because it expands a different authority lifecycle. Automatic
language-aware disproof of safe environment references is a separate possible
improvement and does not solve the reviewed public-literal case by itself.

Changes that weaken the admission, secret-scanning, symlink/custody,
byte-drift, no-egress or qualification boundary require a new ADR review before
implementation.
