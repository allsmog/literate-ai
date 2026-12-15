# PR #723: HTTP cache reference history archive

[PR #723](https://github.com/jordanhubbard/literate-ai/pull/723) preserves the
original `preserve/shutdown-20261209/f1a59afeeb90` and
`qual/http-cache-reference` branch tip from before the shared-storage migration.
`archive/pr-723-http-cache-reference` pins that exact tip and its ancestors
independently of the draft PR and its preservation branch. This is a recovery
archive, not a change to land. Do not rebase, squash, or merge it to preserve it.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/f1a59afeeb9044253e59977087bbdf3efea6f277) | `f1a59afeeb9044253e59977087bbdf3efea6f277` |
| Sole parent | `178421aefa565da6dfb3b08eebb21c23a524b109` |
| Complete tip tree | `f27e3e18c670674159914feb7f27c8fb4613157d` |
| Follow-up main snapshot | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Merge base with that snapshot | `2e7afdb38a1d0beeb681e4285128a8e079215f50` |

## Verification and limits

- The open draft and published `preserve/sparky/20261214/qual/http-cache-reference`
  branch resolved to the original tip. Git object connectivity and recomputed
  commit and root tree IDs passed; the commit, parent and tree matched GitHub.
- The archive was 959 commits ahead of the audited main snapshot and 463 behind.
  Across 531 other published branches and 415 other open or merged PR heads,
  every ancestor of the archive tip was reachable, but the tip and its exact
  complete tree were not. The tip only adds the historical two-FreeBSD-worker
  qualification receipt. These checks establish Git history coverage, not
  functional equivalence or current qualification.
- The credential-pattern recheck covered 959 commit messages, 2,582 changed
  path names, and all 6,220 raw blobs reachable from the archive but not from
  the audited main or vteam tips. Every blob rehashed to its Git ID. The only
  hit was a private-key marker inside a rejection-test comment fixture, with
  no key material. GitGuardian passed on the draft. A pattern scan does not
  establish that the history is free of secrets.
- The draft records a source-side audit of the original branches and activity
  checks on the source checkout and linked worktrees. Those source-only refs
  and worktrees were not available for independent inspection here. This
  archive check did not relocate the checkout, execute archived code, or rerun
  implementation tests.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-723-http-cache-reference
  archive=refs/tags/archive/pr-723-http-cache-reference
  test "$(git rev-parse "$archive^{commit}")" = f1a59afeeb9044253e59977087bbdf3efea6f277
  test "$(git rev-parse "$archive^1")" = 178421aefa565da6dfb3b08eebb21c23a524b109
  test "$(git rev-parse "$archive^{tree}")" = f27e3e18c670674159914feb7f27c8fb4613157d
  git diff-tree --no-commit-id --name-status -r "$archive^{commit}"
)
```
