# PR #684: Node launch contract history archive

[Draft PR #684](https://github.com/jordanhubbard/literate-ai/pull/684) preserves
local history before the planned move to shared source storage. The original
branch names were `preserve/shutdown-20261209/12ca2257de9f` and
`work/452-node-launch-contract`. The published branch is
`preserve/sparky/20261214/work/452-node-launch-contract`. The annotated tag
`archive/pr-684-node-launch-contract` pins the unchanged history independently
of the draft and branch. Preserve this snapshot as-is; do not rebase, squash,
or merge it to land the archive.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/12ca2257de9f327bf3fc3d1476696b3b3d9b55c1) | `12ca2257de9f327bf3fc3d1476696b3b3d9b55c1` |
| Tip parent | `aa7171997af39e143929634706cb655933100064` |
| Complete tip tree | `096c840288d05fd60eb4731aea1ab3bc305903a2` |
| Annotated tag object | `9f04cec5c891e960f304f0bd8e93565b98a223e7` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `0428c8da41b3d6a896dce36678e96d39dadbc1c5` |

## Verification and limits

- GitHub commit metadata and a non-shallow bare fetch agreed on the tip, parent,
  and tree. Both the published branch and the draft resolved to the original
  tip. The tip has 3,206 reachable commits. `git fsck --full` passed without an
  alternate object store.
- The archive is 1,937 commits ahead of both audited integration tips, 441
  behind `main` and 497 behind vteam. Git's patch comparison found equivalents
  for 13 of the 1,642 archive-side non-merge commits against each integration
  tip. Neither integration tip contains the original archive tip.
- Of 533 advertised branch heads and 512 PR heads, only the published branch
  and #684 pointed at the exact tip. GitHub also associated only #684 with
  that commit. [PR #497](https://github.com/jordanhubbard/literate-ai/pull/497)
  closed unmerged at an ancestor; the archive contains 812 commits not
  reachable from that review's head. The original submission reports a broader
  audit of open and merged review coverage.
- GitGuardian reported a neutral result because it could not complete the scan.
  The independent local check screened and rehashed 26,038 distinct objects:
  all 23,233 objects absent from both audited integration histories (1,937
  commits, 11,885 trees, and 9,411 blobs), plus all 5,452 distinct tip blobs,
  with overlap counted once. The project's ten static intake patterns matched
  12 test blobs across those scopes: nine synthetic URL inputs, two private-key
  opening markers with no payload, and one Slack-shaped rejection fixture with
  a dummy digit sequence. No matches remained unexplained. The
  [source inventory marker fixture](https://github.com/jordanhubbard/literate-ai/blob/12ca2257de9f327bf3fc3d1476696b3b3d9b55c1/tests/critical/test_source_inventory_credentials.py#L28-L46)
  was byte-identical at the tip, its parent, and both integration tips. Pattern
  checks cannot prove the absence of secrets.
- The draft reports passing source and linked-worktree activity checks. The
  original source checkout was not inspected in this audit. The verification
  checkout started clean with no linked worktrees or Git lock files. No
  checkout was relocated or retired, no archive code was executed, and
  implementation tests were not rerun.

## Verify recovery without a checkout

Fetch only the tag and its history into a fresh bare repository. The check
leaves the current checkout and refs alone. After it passes, the two optional
commands restore the original names as local refs in that bare repository.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  repo=$(mktemp -d)
  tag=archive/pr-684-node-launch-contract
  archive=refs/tags/$tag
  git -C "$repo" init --bare --quiet
  git -C "$repo" fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag "$tag"
  test "$(git -C "$repo" for-each-ref --format='%(refname)')" = "$archive"
  test "$(git -C "$repo" rev-parse --is-shallow-repository)" = false
  test ! -e "$repo/objects/info/alternates"
  test "$(git -C "$repo" cat-file -t "$archive")" = tag
  test "$(git -C "$repo" rev-parse "$archive")" = 9f04cec5c891e960f304f0bd8e93565b98a223e7
  tip=$(git -C "$repo" rev-parse "$archive^{commit}")
  test "$tip" = 12ca2257de9f327bf3fc3d1476696b3b3d9b55c1
  test "$(git -C "$repo" show -s --format=%P "$tip")" = aa7171997af39e143929634706cb655933100064
  test "$(git -C "$repo" rev-parse "$tip^{tree}")" = 096c840288d05fd60eb4731aea1ab3bc305903a2
  test "$(git -C "$repo" rev-list --count "$tip")" = 3206
  git -C "$repo" fsck --full --no-dangling --no-reflogs "$archive"
  printf 'Verified archive in %s\n' "$repo"

  # Optional: recreate the original names in the recovery repository only.
  # git -C "$repo" branch preserve/shutdown-20261209/12ca2257de9f "$tip"
  # git -C "$repo" branch work/452-node-launch-contract "$tip"
)
```
