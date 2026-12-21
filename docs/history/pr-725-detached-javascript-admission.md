# PR #725: Detached JavaScript syntax admission archive

[PR #725](https://github.com/jordanhubbard/literate-ai/pull/725) preserves ten
original commits from a clean detached worktree found during shared-storage
migration. The migration review identified the source worktree and its Git store
as Literate AI despite the historical worktree name. The archived tree's project
manifest independently identifies it as `literate-ai`.

`archive/pr-725-detached-javascript-admission` pins the original tip separately
from the draft PR and its branch. The draft is for recovery and review, not an
implementation to land as-is. Do not rebase, squash, or merge it to preserve it.

| Identity | Git object |
| --- | --- |
| Original detached tip | [`0619263af96657370146a45481682bde06b7a700`](https://github.com/jordanhubbard/literate-ai/commit/0619263af96657370146a45481682bde06b7a700) |
| Parent of the first archived commit | `ccbdbe8eb20cb213599f8db6caf0d29ca2bddcb6` |
| Complete detached-tip tree | `3edb1b5bb570e12276a26712a0be00b88780d841` |
| Main snapshot recorded by the PR | `45b1debb6e00a39a29bbf3d0f5124db4e09a9ee1` |
| Main snapshot used in the follow-up audit | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |

## Verification and limits

- The published preservation branch and PR head point to the same exact tip.
  The ten commits and their original parent links match the PR's history.
- The migration audit reported no ancestry or exact tree match across the
  audited source branch histories, main, or other open and merged review tips.
  The follow-up used a non-shallow Git store with 531 other published branch
  heads (including main) and 415 other open or merged PR heads. Across their
  7,352 reachable commits, none contained the detached tip in its history or
  had the detached tip's complete tree. Source-only refs and the original
  worktree were not available for independent inspection in the follow-up.
- `git cherry` marked the same four commits as patch-equivalent against both
  main snapshots: `64d30ea2`, `cbc48e5d`, `c160dda1`, and `1c09e748`. That does
  not establish equivalence or obsolescence of the other six, so the tag
  retains all ten.
- A credential-pattern scan covered every commit message, changed path name,
  and all 39 distinct changed blob versions, including intermediate and binary
  content. It found no matches. GitGuardian also passed on the draft. A
  pattern scan is not proof that history contains no secrets.
- No source files, original source refs, or archive branch commits were changed.
  No archived code was executed and implementation tests were not rerun.

## Inspect without checking out the archive

```sh
(
  set -e
  git fetch origin tag archive/pr-725-detached-javascript-admission
  archive=refs/tags/archive/pr-725-detached-javascript-admission
  base=ccbdbe8eb20cb213599f8db6caf0d29ca2bddcb6
  test "$(git rev-parse "$archive^{commit}")" = 0619263af96657370146a45481682bde06b7a700
  test "$(git rev-parse "$archive^{tree}")" = 3edb1b5bb570e12276a26712a0be00b88780d841
  test "$(git rev-list --count "$base..$archive")" = 10
  git log --reverse --oneline "$base..$archive"
)
```
