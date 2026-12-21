# PR #711: Worktree-agent history archive

[Draft PR #711](https://github.com/jordanhubbard/literate-ai/pull/711) preserves
`preserve/shutdown-20261209/98cd02df4604` and `worktree-agent-a6059b4583d8aa795`,
two original local branch names for the same commit, from before the planned move
to shared source storage. The published branch is
`preserve/sparky/20261214/worktree-agent-a6059b4583d8aa795`. The annotated tag
`archive/pr-711-worktree-agent-a6059b4583d8aa795` pins the original commit and its
ancestry independently of the draft and branch. Recover from the archive without
rebasing, squashing, or merging the archival PR.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/98cd02df46040710e564be35f364700f64f751a5) | `98cd02df46040710e564be35f364700f64f751a5` |
| Sole parent | `3ad21f13be6bf0d6a4f5ae41fc4fb144d8c8d632` |
| Tip tree | `4b22c1af780a85f52dd97a16f9613b444759674b` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `da4aeaa25c602198cc9f1d685f8078994ca3bb05` |

## Verification and limits

- The draft, its GitHub PR head ref, and the published branch all resolved to the
  original commit. Git connectivity passed in a non-shallow repository, and the
  commit and tree rehashed to their expected IDs. The tip changes six test files
  relative to its parent.
- The archive had 931 commits absent from both audited integration tips by exact
  ancestry. Of 532 advertised branches checked, only the published preservation
  branch contained the original tip. The draft records an audit of open and
  merged review coverage; GitHub's associated-PR lookup for the exact tip
  returned only draft #711. This does not establish patch equivalence.
- The draft records a credential-pattern scan. A bounded recheck of archive-only
  objects covered 931 commit messages, object path labels, and 6,085 distinct
  blobs. The matches were synthetic test assignments, URLs on reserved hosts,
  and one static-intake rejection fixture containing a private-key header
  marker with no key payload. This is not exhaustive credential clearance.
  GitHub's GitGuardian check was neutral because it could not complete scanning.
- The draft records successful source and linked-worktree activity checks. The
  original checkout was unavailable for independent inspection. The audit
  checkout started clean and had no linked worktrees. No checkout was moved or
  retired, no archived code was run, and implementation tests were not rerun.

## Inspect without changing your checkout

Run from a non-shallow clone with the project remote configured as `origin`:

```sh
(
  set -e
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch origin tag archive/pr-711-worktree-agent-a6059b4583d8aa795
  archive=refs/tags/archive/pr-711-worktree-agent-a6059b4583d8aa795
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = 98cd02df46040710e564be35f364700f64f751a5
  test "$(git rev-parse "$archive^1")" = 3ad21f13be6bf0d6a4f5ae41fc4fb144d8c8d632
  test "$(git rev-parse "$archive^{tree}")" = 4b22c1af780a85f52dd97a16f9613b444759674b
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
