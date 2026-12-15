# PR #714: Reviewed cells history archive

[PR #714](https://github.com/jordanhubbard/literate-ai/pull/714) preserves
`integrate/14-reviewed-cells` from before the planned move to shared source
storage. The original branch, the preservation branch
`preserve/sparky/20261214/integrate/14-reviewed-cells`, and the PR head all point to
the same original tip. The annotated tag `archive/pr-714-reviewed-cells` pins that
tip and all its ancestors independently of those refs. The draft is for recovery,
not for rebasing, squashing, or merging into active development.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/a5bee312c0cfd9e5561682c76cd4bea898a169c0) | `a5bee312c0cfd9e5561682c76cd4bea898a169c0` |
| Tip parent | `562ef581a98a9d703d6e6c92b383eed56e9614bb` |
| Tip tree | `5b99b8d735e11a4618ea1b0d3372181bc891b9fc` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Merge base with audited main | `69cb8eb034f94e5ce0a3c73c0f8ab92090cc1037` |

## Verification and limits

- Recomputed the commit and tree object IDs and checked connectivity with a
  non-shallow Git store. The 20 archive-only commits (eight merges) exactly
  match the PR's commit list. At audit time, the archive was 20 commits ahead
  of `main` and 513 behind.
- The exact tip was not reachable from the 530 other published branch heads
  or the 415 other open or merged PR heads examined. This does not rule out
  equivalent patches or partial coverage elsewhere.
- A bounded credential-pattern scan found no matches across the 20 archive-only
  commit messages, 34 changed path names, and 126 distinct changed blob versions.
  The archived tree also contains a pre-existing source-inventory rejection
  fixture whose test string assigns only a private-key header, not a key payload.
  GitGuardian passed on the draft. Pattern scans cannot prove absence of secrets.
- The draft reports successful checks of the original source checkout and linked
  worktrees. The original checkout was unavailable for independent inspection;
  the audit checkout started clean with no linked worktrees. No checkout was
  relocated or retired.
- No archived code was run and implementation tests were not rerun. The draft's
  existing Ubuntu/Python 3.11 check failed at `Run conformance gates`; this
  archive does not qualify the implementation for landing or release.

## Inspect without changing your checkout

Run from a non-shallow clone with the project remote configured as `origin`:

```sh
(
  set -e
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch origin tag archive/pr-714-reviewed-cells
  archive=refs/tags/archive/pr-714-reviewed-cells
  base=69cb8eb034f94e5ce0a3c73c0f8ab92090cc1037
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = a5bee312c0cfd9e5561682c76cd4bea898a169c0
  test "$(git rev-parse "$archive^1")" = 562ef581a98a9d703d6e6c92b383eed56e9614bb
  test "$(git rev-parse "$archive^{tree}")" = 5b99b8d735e11a4618ea1b0d3372181bc891b9fc
  git merge-base --is-ancestor "$base" "$archive"
  test "$(git rev-list --count "$base..$archive")" = 20
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git log --graph --oneline "$base..$archive"
)
```
