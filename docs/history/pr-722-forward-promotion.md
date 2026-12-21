# PR #722: Forward-promotion history archive

[PR #722](https://github.com/jordanhubbard/literate-ai/pull/722) preserves the
original `integrate/1.4-forward-promotion` history from before the checkout
relocation. `archive/pr-722-forward-promotion` pins the exact tip and its
ancestors independently of the draft PR and its preservation branch. This is a
recovery archive, not a change to land. Do not rebase, squash, or merge it to
preserve it.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/eda5c4af62f6f47686e34fa94a9da300b8abd82f) | `eda5c4af62f6f47686e34fa94a9da300b8abd82f` |
| First parent (same tree as the tip) | `03c8ae11046c3e3b44abf479be1ff7ddb7f89423` |
| Second parent | `868d2272b21eb9f4ad2a30d1441567e3c7148b87` |
| Complete tip tree | `25dd73257573c8ac254871a1834e05bc1b02e7fc` |
| Audited main snapshot | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |

## Verification and limits

- Both published branches (`integrate/1.4-forward-promotion` and the draft's
  preservation branch) and the PR head resolved to the original tip. Git
  object connectivity passed, and the rehashed tip and tree matched GitHub.
- The tip was 19 commits ahead of the audited main snapshot and 687 behind.
  Excluding the two archive branches and PR #722, 530 published branches and
  415 open or merged review heads did not cover ten archive commits (including
  the tip) or the exact tip tree. The merge tip matches its first parent's tree,
  but preserving the exact commit preserves both parents and the merge ancestry.
- A credential-pattern recheck of 19 commit messages, 155 changed path names,
  and 103 raw blobs reachable from the archive but not from the audited main or
  work-branch tips found no matches. The archived credential-rejection fixture
  is byte-identical to the fixture on both comparison branches: it contains a
  private-key marker as test input, not key material. This is consistent with
  the marker-only finding in the draft's original audit. GitGuardian passed on
  the draft; neither check proves the absence of all secrets.
- The draft records source-checkout and linked-worktree activity checks. The
  original source checkout was not available here to independently rerun those
  checks. The verification checkout was clean. No checkout was relocated,
  archived code executed, or implementation tests rerun as part of this audit.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-722-forward-promotion
  archive=refs/tags/archive/pr-722-forward-promotion
  test "$(git rev-parse "$archive^{commit}")" = eda5c4af62f6f47686e34fa94a9da300b8abd82f
  test "$(git rev-parse "$archive^1")" = 03c8ae11046c3e3b44abf479be1ff7ddb7f89423
  test "$(git rev-parse "$archive^2")" = 868d2272b21eb9f4ad2a30d1441567e3c7148b87
  test "$(git rev-parse "$archive^{tree}")" = 25dd73257573c8ac254871a1834e05bc1b02e7fc
  git show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
