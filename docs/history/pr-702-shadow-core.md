# PR #702: `feat/1.4-shadow-core` history archive

[Draft PR #702](https://github.com/jordanhubbard/literate-ai/pull/702) and the
branch `preserve/sparky/20261214/feat/1.4-shadow-core` retain the exact tip of
`feat/1.4-shadow-core` from before the planned move to shared source storage.
The annotated tag `archive/pr-702-shadow-core` pins the same history independently
of the branches and draft. This is a recovery snapshot; do not rebase, squash,
or merge the draft as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/712b99fdf1227e9ed071543896aca947d0670713) | `712b99fdf1227e9ed071543896aca947d0670713` |
| First parent | `b090bab6035133872fb94689bd94719336793ab7` |
| Second parent | `f18dbd52435eb481e134239033c010d38274f2aa` |
| Tip tree | `41077af06703390bc26676a7bad8f70aed25ca88` |
| Annotated tag object | `0a21fba6a7b04b910f64dba53293d77b1a9a5076` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip | `dafae77186a5608ef972ef38f2c81c82c5f8b143` |

## Verification and limits

- A fresh bare repository fetched only the published tag without a shallow
  boundary or alternate object store. The tag, commit, ordered parents, and
  tree IDs matched, and Git connectivity passed.
- The archive was 39 commits ahead of and 621 behind the audited `main`, and
  39 ahead of and 659 behind the audited vteam branch. Among 533 advertised
  branch heads and 512 advertised PR heads, only the two named branches and
  PRs [#322](https://github.com/jordanhubbard/literate-ai/pull/322) and #702
  contained the exact tip. The 39 commits were exclusive to those four refs.
  PR #322 was closed without merging. The head of merged
  [PR #320](https://github.com/jordanhubbard/literate-ai/pull/320) is an ancestor
  of the archive, and merged [PR #588](https://github.com/jordanhubbard/literate-ai/pull/588)
  contains related shadow-qualification work. Neither merge contains the
  archive tip. Git's patch-ID comparison found no match on `main` for the 32
  non-merge commits in the archive-only range; this is not a behavioral review.
- GitGuardian passed on PR #702. A bounded credential-pattern recheck rehashed
  and scanned 39 exclusive commits, 267 trees, and 144 blobs, as well as 374
  object path labels and 81 distinct changed paths. It found no matches. The
  source-inventory rejection fixture, whose blob is shared with the audited
  `main`, was inspected separately: its private-key string contains only the
  opening delimiter, with no key body. A pattern scan is not exhaustive
  credential clearance.
- The draft records that source and linked-worktree activity checks passed.
  The original checkout was not available for independent activity verification.
  The verification checkout started clean and had no linked worktrees. No
  checkout was relocated or retired, no archived code was executed, and
  implementation tests were not rerun.

## Verify recovery without a checkout

Run this in a new, empty directory. It fetches only the archive tag into a bare
repository and never checks out or runs archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-702-shadow-core
  archive=refs/tags/archive/pr-702-shadow-core
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 0a21fba6a7b04b910f64dba53293d77b1a9a5076
  test "$(git rev-parse "$archive^{commit}")" = 712b99fdf1227e9ed071543896aca947d0670713
  test "$(git show -s --format=%P "$archive^{commit}")" = 'b090bab6035133872fb94689bd94719336793ab7 f18dbd52435eb481e134239033c010d38274f2aa'
  test "$(git rev-parse "$archive^{tree}")" = 41077af06703390bc26676a7bad8f70aed25ca88
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
