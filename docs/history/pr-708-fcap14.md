# PR #708: fcap14 history archive

[Draft PR #708](https://github.com/jordanhubbard/literate-ai/pull/708) preserves
`recovery/sparky-20261129/fcap14` from before the planned move to shared source
storage. Its head and the published branch
`preserve/sparky/20261214/recovery/sparky-20261129/fcap14` point to the original
tip. The annotated tag `archive/pr-708-fcap14` pins that commit and its ancestry
independently of the draft and branch. Do not rebase, squash, or merge the draft
as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/86d887ff594f172a2fd075890f85855326c9ea2a) | `86d887ff594f172a2fd075890f85855326c9ea2a` |
| Sole parent and merge base with audited `main` | `2c6c2431da2e1f3b6104f6bf1b381aef89412322` |
| Tip tree | `0f6d132c8c7dafa72e8101bab314cd1ef03af66b` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |

## Verification and limits

- Connectivity and the commit and root-tree rehashes passed in a non-shallow
  bare repository. The archive was one commit ahead of and 591 behind audited
  `main`. Of 532 advertised branch heads and 416 open or merged review heads,
  only the preservation branch and #708 contained the exact archive tip.
- [PR #400](https://github.com/jordanhubbard/literate-ai/pull/400) is merged into
  audited `main`. Its merge commit has byte-identical versions of the archive's
  transport implementation and file-ceiling test. That is implementation
  coverage, not preservation of the exact archive commit or all its changes.
- The draft records the original credential-pattern scan, and GitGuardian
  passed. A bounded recheck of the objects reachable from the archive but not
  audited `main` found no matches in one commit, eight trees, five blobs, and
  12 object path labels. The inherited credential-rejection fixture is
  byte-identical to audited `main`; review confirmed a private-key header
  without any key payload and four synthetic assignment matches. These checks
  do not prove the absence of credentials across all history.
- The draft records that the original source and linked-worktree activity checks
  passed. That checkout was unavailable for independent inspection. The audit
  checkout started clean with no linked worktrees. No checkout was relocated or
  retired, no archived code was run, and implementation tests were not rerun.

## Verify recovery without checking out the archive

Run from a non-shallow repository with the Literate AI remote named `origin`.
The tag can be fetched on its own; the preservation branch is not needed.

```sh
(
  set -eu
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch --no-tags origin tag archive/pr-708-fcap14
  archive=refs/tags/archive/pr-708-fcap14
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = 86d887ff594f172a2fd075890f85855326c9ea2a
  test "$(git rev-parse "$archive^1")" = 2c6c2431da2e1f3b6104f6bf1b381aef89412322
  test "$(git rev-parse "$archive^{tree}")" = 0f6d132c8c7dafa72e8101bab314cd1ef03af66b
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
