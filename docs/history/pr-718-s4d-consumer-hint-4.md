# PR #718: S4d consumer-hint history archive

[PR #718](https://github.com/jordanhubbard/literate-ai/pull/718) preserves the
original tips of `preserve/shutdown-20261209/cd1d2ca7c126` and
`work/s4d-consumer-hint-4` before the planned relocation to shared source
storage. The published branch is
`preserve/sparky/20261214/work/s4d-consumer-hint-4`. The annotated tag
`archive/pr-718-s4d-consumer-hint-4` pins the same commit and its ancestry
independently of that branch and draft. This is a recovery archive; do not
rebase, squash, or merge it as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/cd1d2ca7c12646bb8009d54c6c3a036a1dce4ef8) | `cd1d2ca7c12646bb8009d54c6c3a036a1dce4ef8` |
| Sole parent | `ef3566e60241681c9890479f1f3bea9948d1b2ef` |
| Complete tip tree | `83049f5d15d39b678a47eff2dfed0131b3ac1ccd` |
| Merge base with audited main and vteam work tips | `57b8238b5c60b9901a6cbab18e551273d6f0a74a` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited vteam work tip (before this record) | `bee68cfc95369c24086375012f6dbf45657f39bb` |

## Verification and limits

- Git connectivity passed. The rehashed commit and tree matched the forge's
  object IDs. The tip changes seven paths relative to its parent. Neither
  audited integration tip contains the exact commit.
- Of 532 published branch heads, 48 open review heads, and 368 merged review
  heads, only the preservation branch and open draft #718 contained the exact
  commit. Related drafts [#682](https://github.com/jordanhubbard/literate-ai/pull/682),
  [#710](https://github.com/jordanhubbard/literate-ai/pull/710), and
  [#713](https://github.com/jordanhubbard/literate-ai/pull/713) cover other
  snapshots, not substitutes for this tip. The common ancestor with #710 is
  `e1bc9b2df457eccdb320a0af71a74ed4cc587c57`; 12 commits (including one merge)
  are reachable from this tip but not from that ancestor.
- GitGuardian passed on #718. A credential-pattern recheck of those 12 commits,
  their newly reachable trees and 48 blobs, and 212 distinct diff paths found
  no matches. The tip tree also contains inherited credential-rejection test
  literals with private-key markers but no key payload; these fixtures match
  the parent. These bounded checks do not prove the absence of secrets.
- The draft records that source and linked-worktree activity checks passed.
  The original checkout was unavailable for independent inspection. The audit
  checkout had no tracked or untracked changes at start and no linked
  worktrees. No checkout was moved or retired. No archived code was run, and
  implementation tests were not rerun.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-718-s4d-consumer-hint-4
  archive=refs/tags/archive/pr-718-s4d-consumer-hint-4
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = cd1d2ca7c12646bb8009d54c6c3a036a1dce4ef8
  test "$(git rev-parse "$archive^1")" = ef3566e60241681c9890479f1f3bea9948d1b2ef
  test "$(git rev-parse "$archive^{tree}")" = 83049f5d15d39b678a47eff2dfed0131b3ac1ccd
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
