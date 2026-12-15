# PR #726: Saved working-state archive

[PR #726](https://github.com/jordanhubbard/literate-ai/pull/726) records a Git
stash archived before a storage migration. `archive/pr-726-saved-stash` pins
that exact commit independently of the PR and its branch. This is a recovery
snapshot, not a change to land on the current implementation. Do not rebase,
squash, or merge the archive to preserve it.

| Identity | Git object |
| --- | --- |
| Original stash (retained source backup) | `22150c3258394a6eb2b32f9545de1d15750c9dc0` |
| [Archive commit](https://github.com/jordanhubbard/literate-ai/commit/07c256b973544eba3c03aadeb30d3e471549cce3) | `07c256b973544eba3c03aadeb30d3e471549cce3` |
| Archive parent (original base recorded in the PR) | `35138ff38fcd61d1a6b6adbd6cce59e918f49ad0` |
| Complete archived tree | `e3b6223784c81959329b951200353ae3bb1b0314` |

## Verification and limits

- The source-side audit recorded in the PR covers the stash base, saved
  index, tracked working tree, and optional untracked tree. It reports that
  the saved index already matches history, and that the original stash and
  reflog remain unchanged in the retained backup. The original stash object
  was unavailable in the verification checkout. The archive alone does not
  recreate the staged/unstaged split or stash reflog.
- The local snapshot and GitHub Git commit metadata agree on the parent and
  tree. The tree contains 5,310 paths, including six executable files. Relative
  to the parent, it has ten modified files, two added files, and no deletions.
- Across the reachable history of the archive parent, `a59e7863` (main), and
  `42d50051` (vteam), no commit had this tree. All twelve modified or added
  paths have blob IDs absent from those histories.
- A full-byte pass recomputed the Git object IDs and checked credential
  patterns in 3,362 distinct blobs (including binary content); it found no
  matches in blobs absent from those histories. GitGuardian passed on the PR.
  No archived implementation code was executed and implementation tests were
  not rerun.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-726-saved-stash
  archive=refs/tags/archive/pr-726-saved-stash
  test "$(git rev-parse "$archive^{commit}")" = 07c256b973544eba3c03aadeb30d3e471549cce3
  test "$(git rev-parse "$archive^1")" = 35138ff38fcd61d1a6b6adbd6cce59e918f49ad0
  test "$(git rev-parse "$archive^{tree}")" = e3b6223784c81959329b951200353ae3bb1b0314
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
