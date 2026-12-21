# PR #716: Worktree-agent history archive

[PR #716](https://github.com/jordanhubbard/literate-ai/pull/716) preserves the
original tip of `preserve/shutdown-20261209/bfb77f0eee24` and
`worktree-agent-ac948e31aa6abdcc2` from before the planned move to shared source
storage. The published branch is
`preserve/sparky/20261214/worktree-agent-ac948e31aa6abdcc2`. The annotated tag
`archive/pr-716-worktree-agent-ac948e31aa6abdcc2` pins the original commit and its
ancestry independently of the draft and branch. This is a recovery archive; do
not rebase, squash, or merge it as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/bfb77f0eee2425bdf9fd78f343aa0722d44bce1b) | `bfb77f0eee2425bdf9fd78f343aa0722d44bce1b` |
| Sole parent | `3ad21f13be6bf0d6a4f5ae41fc4fb144d8c8d632` |
| Tip tree | `863f231304aa32cdad20231561567dc59e833523` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited vteam work tip (before this record) | `2322d95491f89abd872946bf5d3e253fb5f4e9b7` |

## Verification and limits

- The draft, the published branch, and GitHub's PR head ref resolved to the exact
  original commit. A non-shallow repository passed Git connectivity checks, and
  rehashing the commit and tree matched their object IDs. The tip changes five
  files relative to its parent.
- The tip was 931 commits ahead of the audited main tip and 467 behind, with
  four best common ancestors. Of 532 published branches, 48 open PR heads, and
  368 merged PR heads, only the preservation branch and draft #716 contained the
  exact tip. This establishes Git ancestry, not patch equivalence or release
  qualification.
- A credential-pattern recheck covered 931 commit messages, 2,553 changed path
  names, and 6,084 blobs reachable from the archive but not from either audited
  integration tip. Flagged URLs used reserved hosts and flagged assignments were
  test literals. The sole private-key match was a comment in the static-intake
  rejection fixture, with no key payload. No credential was identified by this
  bounded scan. The current GitGuardian check was neutral because it could not
  complete scanning; that check is not independent credential clearance.
- The draft records successful source and linked-worktree activity checks. The
  original checkout was unavailable for independent inspection. The audit
  checkout had no tracked or untracked changes at start and no linked worktrees.
  No checkout was moved or retired, no archived code was run, and implementation
  tests were not rerun.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-716-worktree-agent-ac948e31aa6abdcc2
  archive=refs/tags/archive/pr-716-worktree-agent-ac948e31aa6abdcc2
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = bfb77f0eee2425bdf9fd78f343aa0722d44bce1b
  if [ "$(git rev-parse --is-shallow-repository)" = true ]; then
    printf '%s\n' 'Use a non-shallow clone to verify the parent and ancestry.' >&2
    exit 1
  fi
  test "$(git rev-parse "$archive^1")" = 3ad21f13be6bf0d6a4f5ae41fc4fb144d8c8d632
  test "$(git rev-parse "$archive^{tree}")" = 863f231304aa32cdad20231561567dc59e833523
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
