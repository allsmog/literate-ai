# PR #707: Worktree-agent history archive

[Draft PR #707](https://github.com/jordanhubbard/literate-ai/pull/707) preserves the
original tip shared by `preserve/shutdown-20261209/8440e9187d34` and
`worktree-agent-a8b2c144fd52651b8` from before the planned move to shared source
storage. The published branch is
`preserve/sparky/20261214/worktree-agent-a8b2c144fd52651b8`. The annotated tag
`archive/pr-707-worktree-agent-a8b2c144fd52651b8` pins the original commit and its
ancestry independently of the draft and branch. Do not rebase, squash, or merge
this draft as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/8440e9187d34181dbd0557a40ba75fcb0828b4e4) | `8440e9187d34181dbd0557a40ba75fcb0828b4e4` |
| Sole parent | `3ad21f13be6bf0d6a4f5ae41fc4fb144d8c8d632` |
| Tip tree | `4bec2f27a482342de39476e26c812408f1e0083e` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `a6c4453131e6f150011f299fc770a4e4d364ad08` |

## Verification and limits

- The GitHub draft head, its Git ref, and the published branch all resolved to
  the original commit. Git connectivity passed in a non-shallow bare repository,
  and the commit and root tree rehashed to the IDs above. The tip changes four
  smoke-test files relative to its parent.
- The archive was 931 commits ahead of and 467 behind audited `main` by exact
  ancestry; the same 931 commits were absent from the audited vteam branch.
  Across 532 advertised branch heads and 416 open or merged review heads, only
  the preservation branch and draft #707 contained the exact tip. This says
  nothing about equivalent patches that landed under other commit IDs.
- The draft records the original credential-pattern scan. A bounded recheck of
  history absent from audited `main` scanned 931 commit messages, 6,083 blobs,
  and 11,839 object path labels. Matches were synthetic test assignments, test
  URLs on reserved hosts, and one private-key header in a rejection fixture
  with no key payload. No matches remained unresolved under those rules. This
  is not exhaustive credential clearance; GitGuardian was neutral because it
  could not complete scanning.
- The draft records the original source and linked-worktree activity checks as
  passed. The original checkout was not available for independent inspection;
  the audit checkout started clean with no linked worktrees. No checkout was
  moved or retired. No archived code was run, and implementation tests were not
  rerun.

## Verify recovery without a checkout

The tag can be recovered on its own. Run this in a new, empty directory; it
creates a bare Git repository and never checks out the archived code:

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git \
    tag archive/pr-707-worktree-agent-a8b2c144fd52651b8
  archive=refs/tags/archive/pr-707-worktree-agent-a8b2c144fd52651b8
  test "$(git rev-parse --is-shallow-repository)" = false
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = 8440e9187d34181dbd0557a40ba75fcb0828b4e4
  test "$(git rev-parse "$archive^1")" = 3ad21f13be6bf0d6a4f5ae41fc4fb144d8c8d632
  test "$(git rev-parse "$archive^{tree}")" = 4bec2f27a482342de39476e26c812408f1e0083e
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
