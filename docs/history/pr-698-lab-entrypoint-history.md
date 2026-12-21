# PR #698: Lab entrypoint history archive

[Draft PR #698](https://github.com/jordanhubbard/literate-ai/pull/698) preserves
`docs/14-lab-entrypoint-history` and its local backup ref
`preserve/shutdown-20261209/5704ec0da2cb` before the planned move to shared
source storage. The published branch
`preserve/sparky/20261214/docs/14-lab-entrypoint-history` points to the unchanged
original commit. The annotated tag `archive/pr-698-lab-entrypoint-history`
keeps that commit and its ancestry reachable independently of the draft and
its branch. This is a recovery snapshot, not a change to rebase, squash, or
merge into current labs.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/5704ec0da2cb8e8f5cb9addf3996c0fd13a86330) | `5704ec0da2cb8e8f5cb9addf3996c0fd13a86330` |
| Sole parent and merge base with audited `main` | `de035d6ead11e7927be3a507e8163c2f19773ad8` |
| Tip tree | `76f98494a61e5d3a3508e63316284305fb7110a9` |
| Annotated tag object | `518a13f35c86cb59569924e9c7857f0c9b9c44f3` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `ebfbfe90fb7d51afbfc41f33767acb87d2943c29` |

## Verification and limits

- The draft, preservation branch, and archive tag resolve to the same commit.
  A non-shallow bare repository fetched only the tag, with no alternate object
  store. The tag, commit, parent, and tree IDs matched and Git's connectivity
  check passed.
- The snapshot was one commit ahead of and 499 behind the audited `main`, and
  one ahead of and 541 behind the audited vteam tip. GitHub associated the
  exact commit only with PR #698, and `git cherry` found no patch-ID match on
  the audited `main`. The archived patch describes the six published 1.3.1 labs;
  merged [PR #679](https://github.com/jordanhubbard/literate-ai/pull/679) now
  documents the newer 14-lab 1.5.1 curriculum. The archived patch is not a
  substitute for that refresh.
- GitGuardian passed on the exact draft head. A bounded credential-pattern
  recheck rehashed and scanned the one commit, four trees, and three blobs
  reachable from the snapshot but not the audited `main`; none matched. The
  inherited source-inventory rejection fixture was byte-identical to `main`
  and contains a private-key opening marker, not a key body. Pattern matching
  does not prove the absence of secrets.
- The draft records that source and linked-worktree activity checks passed.
  The original checkout was not available for an independent recheck. The
  verification checkout started clean with no linked worktrees. No checkout
  was moved or retired; no archived code was executed and implementation
  tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. The following fetches only the archive tag and
never checks out or executes archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-698-lab-entrypoint-history
  archive=refs/tags/archive/pr-698-lab-entrypoint-history
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 518a13f35c86cb59569924e9c7857f0c9b9c44f3
  test "$(git rev-parse "$archive^{commit}")" = 5704ec0da2cb8e8f5cb9addf3996c0fd13a86330
  test "$(git show -s --format=%P "$archive^{commit}")" = de035d6ead11e7927be3a507e8163c2f19773ad8
  test "$(git rev-parse "$archive^{tree}")" = 76f98494a61e5d3a3508e63316284305fb7110a9
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
