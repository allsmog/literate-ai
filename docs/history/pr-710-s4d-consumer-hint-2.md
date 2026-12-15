# PR #710: S4d consumer-hint 2 history archive

[Draft PR #710](https://github.com/jordanhubbard/literate-ai/pull/710) preserves
`work/s4d-consumer-hint-2` from before the planned move to shared source
storage. The draft head and the published preservation branch,
`preserve/sparky/20261214/work/s4d-consumer-hint-2`, point to the original tip.
The annotated tag `archive/pr-710-s4d-consumer-hint-2` pins that commit and its
ancestry independently of the draft and branch. Use the archive for recovery;
do not rebase, squash, or merge the draft as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/93c9ef81ff53884697f312fecfc8dd28b174916d) | `93c9ef81ff53884697f312fecfc8dd28b174916d` |
| Sole parent | `cbb3b0215e72d71052c2de33038fb5ed01a683f4` |
| Tip tree | `b7d29f3eaaff301a5a883575a286e41a3b9f7b3d` |
| Parent of the oldest archive-exclusive commit | `e1bc9b2df457eccdb320a0af71a74ed4cc587c57` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |

## Verification and limits

- Git connectivity passed in a non-shallow repository. The original commit and
  tree rehashed to their expected IDs. The archive was 1,432 commits ahead of
  and 455 behind the audited `main` tip; those counts are not unique work.
- Among 532 advertised branch heads and 416 open or merged review heads, only
  the preservation branch and draft #710 contained the exact tip. Four commits
  were reachable only from those two refs in the survey. Related archives
  [#713](pr-713-s4d-consumer-hint-3.md) and
  [#718](pr-718-s4d-consumer-hint-4.md) share older history but do not contain
  this tip. Exact ancestry does not establish patch equivalence.
- The draft records the original credential-pattern scan; GitGuardian passed.
  A bounded recheck of the four exclusive commit messages, 15 changed paths,
  44 object path labels, 27 trees, and 21 blobs found no pattern matches.
  Two inherited rejection-test literals were unchanged from the archive
  baseline and contain private-key headers without key payloads. These checks
  do not prove that the entire history is free of credentials.
- The draft records successful source and linked-worktree activity checks. The
  original checkout was unavailable for independent inspection. The audit
  checkout started clean and had no linked worktrees. No checkout was moved or
  retired, no archived code was run, and implementation tests were not rerun.

## Inspect without changing your checkout

Run from a non-shallow clone with the project remote configured as `origin`:

```sh
(
  set -e
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch --no-tags origin tag archive/pr-710-s4d-consumer-hint-2
  archive=refs/tags/archive/pr-710-s4d-consumer-hint-2
  baseline=e1bc9b2df457eccdb320a0af71a74ed4cc587c57
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = 93c9ef81ff53884697f312fecfc8dd28b174916d
  test "$(git rev-parse "$archive^1")" = cbb3b0215e72d71052c2de33038fb5ed01a683f4
  test "$(git rev-parse "$archive^{tree}")" = b7d29f3eaaff301a5a883575a286e41a3b9f7b3d
  git merge-base --is-ancestor "$baseline" "$archive"
  test "$(git rev-list --count "$baseline..$archive")" = 4
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager log --oneline "$baseline..$archive"
)
```
