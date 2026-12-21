# PR #713: S4d consumer-hint 3 history archive

[PR #713](https://github.com/jordanhubbard/literate-ai/pull/713) preserves
`work/s4d-consumer-hint-3` from before the planned move to shared source
storage. The draft head and its preservation branch,
`preserve/sparky/20261214/work/s4d-consumer-hint-3`, point to the original tip.
The annotated tag `archive/pr-713-s4d-consumer-hint-3` pins the same commit and
its ancestry independently of those refs. Use the archive for recovery, not
for rebasing, squashing, or merging the draft into active development.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/a4c5d96bea77928f4e59dc1f841b8d1209326eb8) | `a4c5d96bea77928f4e59dc1f841b8d1209326eb8` |
| Sole parent | `bdc22cb413d10a12094c6a2379c150edda66be16` |
| Complete tip tree | `8394641cd450d2b4477bcfcb9111e90d08f036a4` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Parent of the oldest archive-exclusive commit | `d7ac6fbb52ab08348fc59a09f2d6c1ac9fdc3786` |

## Verification and limits

- Git connectivity passed in a non-shallow checkout. The original commit and
  tree rehashed to the expected IDs. Relative to the audited `main` tip, the
  archive was 1,310 commits ahead and 455 behind. Those counts include divergent
  history already covered by other refs; they are not counts of unique work.
- Among 532 published branch heads and 416 open or merged PR heads, only the
  preservation branch and PR #713 contained the exact tip. Five commits were
  reachable only from those two refs in that survey. The related
  [PR #718 archive](pr-718-s4d-consumer-hint-4.md) shares older history but does
  not contain this tip. The survey does not rule out equivalent patches.
- GitGuardian passed on the draft, whose description records the original
  credential-pattern scan. A bounded recheck of the five exclusive commit
  messages, 15 changed paths, and 28 newly reachable blobs found no matches.
  The inherited source-inventory rejection fixture was unchanged from the
  audited baseline and contains a private-key header marker, not key material.
  These checks do not prove absence of secrets.
- The draft records successful activity checks of the original source checkout
  and linked worktrees. That checkout was unavailable for independent inspection;
  this audit checkout was clean at start and had no linked worktrees. No checkout
  was relocated or retired. No archived code was run, and implementation tests
  were not rerun.

## Inspect without changing your checkout

Run from a non-shallow clone with the project remote configured as `origin`:

```sh
(
  set -e
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch origin tag archive/pr-713-s4d-consumer-hint-3
  archive=refs/tags/archive/pr-713-s4d-consumer-hint-3
  baseline=d7ac6fbb52ab08348fc59a09f2d6c1ac9fdc3786
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = a4c5d96bea77928f4e59dc1f841b8d1209326eb8
  test "$(git rev-parse "$archive^1")" = bdc22cb413d10a12094c6a2379c150edda66be16
  test "$(git rev-parse "$archive^{tree}")" = 8394641cd450d2b4477bcfcb9111e90d08f036a4
  git merge-base --is-ancestor "$baseline" "$archive"
  test "$(git rev-list --count "$baseline..$archive")" = 5
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager log --oneline "$baseline..$archive"
)
```
