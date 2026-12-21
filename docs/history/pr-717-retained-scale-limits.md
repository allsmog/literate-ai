# PR #717: Retained-scale limits history archive

[PR #717](https://github.com/jordanhubbard/literate-ai/pull/717) preserves
`preserve/shutdown-20261209/c03ef9379143` and `qual/retained-scale-limits`
from before the planned relocation to shared source storage. The published branch
is `preserve/sparky/20261214/qual/retained-scale-limits`. The annotated tag
`archive/pr-717-retained-scale-limits` pins the original commit and its ancestry
independently of that branch and draft. This is a recovery archive, not a change
to land. Do not rebase, squash, or merge it as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/c03ef93791433844eafcec983bbd7fc07486ec04) | `c03ef93791433844eafcec983bbd7fc07486ec04` |
| Sole parent | `178421aefa565da6dfb3b08eebb21c23a524b109` |
| Complete tip tree | `53e97362673e525dcbb6b92a9b17affb280cb992` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Merge base with audited main | `2e7afdb38a1d0beeb681e4285128a8e079215f50` |
| Audited vteam work tip (before this record) | `82da1cac7a335a38994fc8626720fb92bc864c05` |

## Verification and limits

- The open draft, the GitHub PR head ref, and the published branch all resolved
  to the exact original tip. Git connectivity passed, and rehashing the commit
  and root tree matched the forge's object IDs. The tip adds only
  `verification/retained-scale-freebsd-1.4-candidate.json` relative to its parent.
- The archive tip was 959 commits ahead of the audited main tip and 463 behind.
  Of 532 published branch heads, 48 open PR heads, and 368 merged PR heads,
  only the preservation branch and draft #717 contained the exact commit. This
  checks Git ancestry, not patch equivalence or current release qualification.
- The credential-pattern recheck covered 959 commit messages, 2,591 changed path
  names, and 6,220 blobs reachable from the archive but not from either audited
  integration tip. The only private-key match was a marker-only comment in a
  static-intake rejection fixture, with no key payload. Flagged test URLs pointed
  at reserved hosts. GitGuardian also passed on the draft. These checks do not
  prove the absence of secrets.
- The draft records successful source-checkout and linked-worktree activity
  checks. The original checkout was not available for independent inspection.
  This verification checkout started clean with no linked worktrees. No checkout
  was moved or retired, no archived code was run, and implementation tests were
  not rerun.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-717-retained-scale-limits
  archive=refs/tags/archive/pr-717-retained-scale-limits
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = c03ef93791433844eafcec983bbd7fc07486ec04
  test "$(git rev-parse "$archive^1")" = 178421aefa565da6dfb3b08eebb21c23a524b109
  test "$(git rev-parse "$archive^{tree}")" = 53e97362673e525dcbb6b92a9b17affb280cb992
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
