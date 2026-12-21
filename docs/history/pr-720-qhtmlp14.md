# PR #720: qhtmlp14 history archive

[PR #720](https://github.com/jordanhubbard/literate-ai/pull/720) preserves the
original `recovery/sparky-20261129/qhtmlp14` snapshot from before the
shared-storage relocation. `archive/pr-720-qhtmlp14` pins the exact tip and its
ancestors independently of the draft and its preservation branch. This is a
recovery archive, not a change to land. Do not rebase, squash, or merge it to
preserve it.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/de5f545c8b871b15d43a2423731aa2586be1a0f6) | `de5f545c8b871b15d43a2423731aa2586be1a0f6` |
| Sole parent and merge base with audited main | `2f4faf253e135ff3b8e4f59512cbe874c30f64e0` |
| Complete tip tree | `15746e48b792384bda153c08d9dc3b6744bfe00e` |
| Audited main snapshot | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited vteam work snapshot | `75b4c823a5fcd11b91b6efe45e5dfdd3a5e5c42c` |

## Verification and limits

- The open draft and the published
  `preserve/sparky/20261214/recovery/sparky-20261129/qhtmlp14` branch resolved to
  the exact tip. Git object connectivity passed, and the rehashed commit and
  root tree matched GitHub. The sole parent was reachable from both audited
  base tips; the archive commit itself was not.
- None of the 531 other published branch heads or 415 other open or merged PR
  heads contained the exact commit or matched its complete tree. The sibling
  [PR #691](https://github.com/jordanhubbard/literate-ai/pull/691) has the same
  parent and the same 77 changed paths, but differs on two of those paths.
  The related [PR #583](https://github.com/jordanhubbard/literate-ai/pull/583)
  was merged into main; it does not establish identity with the archived
  snapshot. These are history checks, not claims of functional equivalence.
- A credential-pattern recheck found no matches in the archive-only commit
  message, 77 changed path names, and 77 newly reachable blobs. The tip also
  inherits a marker-only credential-rejection test fixture with no key payload;
  it was reviewed separately. GitGuardian passed on the draft. Pattern checks
  do not prove the absence of secrets.
- The draft records source-checkout and linked-worktree activity checks. The
  verification checkout was clean, but the original checkout and its linked
  worktrees were not available here for independent inspection. No checkout
  was relocated or retired, and no archived code or implementation tests were
  run for this record.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-720-qhtmlp14
  archive=refs/tags/archive/pr-720-qhtmlp14
  test "$(git rev-parse "$archive^{commit}")" = de5f545c8b871b15d43a2423731aa2586be1a0f6
  test "$(git rev-parse "$archive^1")" = 2f4faf253e135ff3b8e4f59512cbe874c30f64e0
  test "$(git rev-parse "$archive^{tree}")" = 15746e48b792384bda153c08d9dc3b6744bfe00e
  git show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
