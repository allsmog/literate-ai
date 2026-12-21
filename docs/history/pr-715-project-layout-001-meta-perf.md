# PR #715: Project layout performance history archive

[PR #715](https://github.com/jordanhubbard/literate-ai/pull/715) preserves the
original tip of `preserve/shutdown-20261209/af3b5e701bf8` and
`work/project-layout-001-meta-perf` before the planned move to shared source
storage. The published preservation branch is
`preserve/sparky/20261214/work/project-layout-001-meta-perf`. The annotated tag
`archive/pr-715-project-layout-001-meta-perf` pins the exact commit and its
ancestry independently of the draft and its branch. The archive is for recovery,
not for rebasing, squashing, or merging into the active implementation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/af3b5e701bf87719724c798e0dd806ad07a95b1c) | `af3b5e701bf87719724c798e0dd806ad07a95b1c` |
| Sole parent | `4a366c2c3742c3a27df7236b0a3f607ace8b482e` |
| Tip tree | `45298276d2c58e0f715763c43dca232887c1a1de` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited vteam work tip (before this record) | `8b439a65e7001f7fca068ab7f9b06213a967fc46` |

## Verification and limits

- The draft, preservation branch, and GitHub PR head ref resolved to the same
  original commit. GitHub and the local commit agreed on the parent and tree.
  Rehashing the commit and tree matched their object IDs, and Git connectivity
  passed in a non-shallow checkout.
- The original tip was not reachable from either audited integration tip. It
  was 1,730 commits ahead of main and 455 behind, with four best common
  ancestors. The draft records a prior audit of open and merged review coverage;
  GitHub's associated-PR lookup for the exact tip returned only draft #715.
  These checks do not establish patch equivalence or release qualification.
- A bounded credential-pattern recheck covered 1,730 commit messages, 17,754
  Git object path labels, and 8,566 distinct blobs reachable from the archive but
  not from either audited integration tip. The sole match was a private-key
  marker in a static-intake rejection fixture, verified as a comment with no key
  payload. GitGuardian reported a pass on the draft.
- The draft records successful source and linked-worktree activity checks. The
  original checkout was unavailable for independent inspection. The audit
  checkout was clean at start and had no linked worktrees. No checkout was
  relocated or retired, no archived code was executed, and implementation tests
  were not rerun.

## Inspect without changing your checkout

Run from a non-shallow clone with the project remote configured as `origin`:

```sh
(
  set -e
  if [ "$(git rev-parse --is-shallow-repository)" != false ]; then
    printf '%s\n' 'Use a non-shallow clone to verify the parent and ancestry.' >&2
    exit 1
  fi
  git fetch origin tag archive/pr-715-project-layout-001-meta-perf
  archive=refs/tags/archive/pr-715-project-layout-001-meta-perf
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = af3b5e701bf87719724c798e0dd806ad07a95b1c
  test "$(git rev-parse "$archive^1")" = 4a366c2c3742c3a27df7236b0a3f607ace8b482e
  test "$(git rev-parse "$archive^{tree}")" = 45298276d2c58e0f715763c43dca232887c1a1de
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
