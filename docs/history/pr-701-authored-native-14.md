# PR #701: `integrate/authored-native-14` history archive

[Draft PR #701](https://github.com/jordanhubbard/literate-ai/pull/701) preserves
`integrate/authored-native-14` and `preserve/shutdown-20261209/6b2aeca63eca` at
`6b2aeca63eca053e96a7df31eda658439c935ea1`, before the planned move to shared
source storage. The published branch
`preserve/sparky/20261214/integrate/authored-native-14` and the annotated tag
`archive/pr-701-authored-native-14` retain the same unmodified history. The tag
keeps the commit reachable independently of the draft and its branch. This is
a recovery snapshot, not a candidate to rebase, squash, or merge.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/6b2aeca63eca053e96a7df31eda658439c935ea1) | `6b2aeca63eca053e96a7df31eda658439c935ea1` |
| Parent | `e09fb228d1ed4b6fa2d626e93661bc7b3129cc06` |
| Tip tree | `4fb3d5901e66aff9a7fbdc2b57d5c527fe62d16a` |
| Annotated tag object | `b05cb0a736abb7b120e39a07b4190654ec5fd125` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `f503be51471946b7301ffef6733f234ccf0be8df` |

## Verification and limits

- A fresh, non-shallow bare repository fetched only the published tag,
  without an alternate object store. The tag, commit, parent, and tree IDs
  matched, and `git fsck --connectivity-only` passed.
- The archive was 56 commits ahead of and 497 behind the audited `main`, and
  56 ahead of and 536 behind the audited vteam tip. The heads of closed,
  unmerged PRs [#347](https://github.com/jordanhubbard/literate-ai/pull/347) and
  [#401](https://github.com/jordanhubbard/literate-ai/pull/401) are archive
  ancestors. Merged PRs [#584](https://github.com/jordanhubbard/literate-ai/pull/584)
  and [#648](https://github.com/jordanhubbard/literate-ai/pull/648) cover related
  work, but neither head contains the exact archive tip. `git cherry` found
  no patch-ID match on `main` for the 49 non-merge commits in the archive-only
  range. This is not a check for behavioral equivalence.
- GitGuardian passed on PR #701. An independent, bounded credential-pattern
  scan rehashed and scanned the 56 commits, 388 trees, and 272 blobs reachable
  from the archive but not the audited `main`, plus 604 object-path labels
  and 242 distinct changed paths. No patterns matched in that scope. The
  source-inventory rejection fixture (the same blob at both tips) was
  inspected separately: it contains a private-key opening marker, not key
  material. Pattern matching is not exhaustive credential clearance.
- The draft records that activity checks passed on the original source and
  linked worktrees. That checkout was unavailable for independent activity
  verification. The verification checkout started clean with no linked
  worktrees. No checkout was relocated or retired, no archived code was run,
  and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the archive tag into a bare
repository and never checks out or runs archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-701-authored-native-14
  archive=refs/tags/archive/pr-701-authored-native-14
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = b05cb0a736abb7b120e39a07b4190654ec5fd125
  test "$(git rev-parse "$archive^{commit}")" = 6b2aeca63eca053e96a7df31eda658439c935ea1
  test "$(git show -s --format=%P "$archive^{commit}")" = e09fb228d1ed4b6fa2d626e93661bc7b3129cc06
  test "$(git rev-parse "$archive^{tree}")" = 4fb3d5901e66aff9a7fbdc2b57d5c527fe62d16a
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
