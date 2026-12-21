# PR #721: SDK admission limits history archive

[PR #721](https://github.com/jordanhubbard/literate-ai/pull/721) preserves the
original `preserve/shutdown-20261209/ebf3dbeb127f` and
`qual/sdk-admission-limits` history from before the shared-storage relocation.
`archive/pr-721-sdk-admission-limits` pins the exact tip and its ancestors
independently of the draft PR and its preservation branch. This is a recovery
archive, not a change to land. Do not rebase, squash, or merge it to preserve it.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/ebf3dbeb127fe2ea79438f31b30dc641e39e7e57) | `ebf3dbeb127fe2ea79438f31b30dc641e39e7e57` |
| Sole parent | `721c40dd3ee82ed858a144e784f65c4ec8e6f3f9` |
| Complete tip tree | `4b49d83813064ec3cf3491737f69d761cf37f486` |
| Audited main snapshot | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Merge base with that snapshot | `57b8238b5c60b9901a6cbab18e551273d6f0a74a` |
| Audited vteam work snapshot | `b7a9f0231c30dc1b292e3ad98ac63bbbde0af7e6` |

## Verification and limits

- The open draft and the published
  `preserve/sparky/20261214/qual/sdk-admission-limits` branch resolved to the exact
  tip. Git object connectivity passed, and the rehashed commit and root tree
  matched GitHub.
- The archive was 972 commits ahead of the audited main snapshot and 455 behind.
  Two archive commits, including the tip, were not reachable from the 531 other
  published branches or 415 other open or merged PR heads. None of those heads
  matched the archive's complete tip tree. This is Git ancestry coverage, not a
  finding about functional equivalence or current SDK qualification.
- A credential-pattern recheck covered 972 commit messages, 2,600 changed path
  names, and all 6,256 blobs reachable from the archive but not the audited main
  or vteam work tips. The only private-key hit was a marker-only rejection-test
  literal with no key payload. Flagged URL values were test examples at reserved
  hosts or on localhost. GitGuardian also passed on the draft. These checks
  do not prove the absence of secrets.
- The draft records source-checkout and linked-worktree activity checks. The
  original source checkout and its linked worktrees were not available for
  independent inspection here. The verification checkout was clean, but this
  archive check did not authorize retirement, relocate the checkout, execute the
  archived code, or rerun implementation tests.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-721-sdk-admission-limits
  archive=refs/tags/archive/pr-721-sdk-admission-limits
  test "$(git rev-parse "$archive^{commit}")" = ebf3dbeb127fe2ea79438f31b30dc641e39e7e57
  test "$(git rev-parse "$archive^1")" = 721c40dd3ee82ed858a144e784f65c4ec8e6f3f9
  test "$(git rev-parse "$archive^{tree}")" = 4b49d83813064ec3cf3491737f69d761cf37f486
  git show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
