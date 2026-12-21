# PR #709: lapply14 history archive

[Draft PR #709](https://github.com/jordanhubbard/literate-ai/pull/709) preserves
`recovery/sparky-20261129/lapply14` from before the planned move to shared source
storage. The draft's preservation branch is
`preserve/sparky/20261214/recovery/sparky-20261129/lapply14`. The annotated tag
`archive/pr-709-lapply14` pins the original commit and its ancestry independently
of either branch or any PR. This is a recovery archive, not a change to land:
do not rebase, squash, or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/8a619a6f86d5f0a6e3358c656f9fdbf2740db4ed) | `8a619a6f86d5f0a6e3358c656f9fdbf2740db4ed` |
| Sole parent | `4cf527dba3bde487cb7064531d5e8dbb9a9763cc` |
| Tip tree | `4909d619960c2cda51119bfed6f968f0eab99244` |
| Merge base with audited `main` | `8b83f5b967a3abfcd92bfbc93704f30c740718c4` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |

## Verification and limits

- Git connectivity and commit and root-tree rehashes passed in a non-shallow
  bare repository. The tip was 34 commits ahead of and 558 behind the audited
  `main` tip. Those counts measure ancestry, not patch equivalence.
- Among 532 advertised branch heads, both the preservation branch and
  `review/recovered-retained-runtime` pointed to the exact tip. Of 416 open or
  merged review heads, only #709 contained it. The other branch also backs
  [PR #549](https://github.com/jordanhubbard/literate-ai/pull/549), which was
  closed without merging. The archive tip is not an ancestor of audited `main`.
- The draft records the original credential-pattern scan, and GitGuardian
  passed. A bounded recheck of the range reachable from the archive but not
  from audited `main` found no matches in 34 commit messages, 262 tree listings,
  288 blobs, and 516 object path labels. The inherited credential-rejection test
  fixture is byte-identical to `main` and contains a private-key header but no
  key payload. Pattern checks do not prove the absence of secrets.
- The draft records that source and linked-worktree activity checks passed.
  The original source checkout and its linked worktrees were not available for
  independent inspection. No checkout was relocated or retired, no archived
  code was run, and implementation tests were not rerun.

## Verify recovery without checking out the archive

Run from a non-shallow repository with the project remote named `origin`:

```sh
(
  set -e
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch --no-tags origin tag archive/pr-709-lapply14
  archive=refs/tags/archive/pr-709-lapply14
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = 8a619a6f86d5f0a6e3358c656f9fdbf2740db4ed
  test "$(git rev-parse "$archive^1")" = 4cf527dba3bde487cb7064531d5e8dbb9a9763cc
  test "$(git rev-parse "$archive^{tree}")" = 4909d619960c2cda51119bfed6f968f0eab99244
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
