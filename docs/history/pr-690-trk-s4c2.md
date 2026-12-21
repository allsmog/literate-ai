# PR #690: `work/trk-s4c2` history archive

[Draft PR #690](https://github.com/jordanhubbard/literate-ai/pull/690) preserves
`work/trk-s4c2` before the planned move to shared source storage. The published
branch `preserve/sparky/20261214/work/trk-s4c2` and annotated tag
`archive/pr-690-trk-s4c2` point to the original tip. The tag keeps the exact
commit and its ancestors reachable independently of the draft and its branch.
Do not rebase, squash, or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/3763cd5592e3db9f0f4e885809d20ddc65f2f60f) | `3763cd5592e3db9f0f4e885809d20ddc65f2f60f` |
| Sole parent | `3b1a10ac7557ba6d2bea88b35754a87020a2b56d` |
| Complete tip tree | `63decee44740d7dfb91de5396dc2ca18993cde3a` |
| Annotated tag object | `2b6257617afae70412e637cfade03a8a9f3d4a11` |
| Published history boundary for the two exclusive commits | `d804183918752558fddedfd1c9a8e6703b0f5bdb` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `81f75cf74a8616d1ac6dffb1f1206311c3f1d46f` |

## Verification and limits

- The draft head and preservation branch matched GitHub's commit, parent, and
  tree IDs. A fresh, non-shallow bare repository fetched only the published tag,
  without an alternate object store, and passed Git object connectivity checks.
- Of 533 advertised branch heads and 512 advertised PR heads, only the
  preservation branch and PR #690 contained the exact tip or matched its
  complete tree. The tip and its parent were exclusive to those two refs. Other
  drafts, including [#703](https://github.com/jordanhubbard/literate-ai/pull/703),
  share the older boundary commit, not the two exclusive commits.
- The archive was 1,145 commits ahead of and 455 behind the audited `main`, and
  1,145 ahead of and 505 behind the audited vteam tip. `git cherry` found no
  patch-ID match for either exclusive commit in the two integration histories.
  These checks do not establish behavioral equivalence.
- GitGuardian passed on the exact draft head. A local credential-pattern
  recheck covered the two exclusive commits, 15 trees, 10 blobs, and eight
  changed path names without a match. The inherited [source-inventory rejection
  fixture](https://github.com/jordanhubbard/literate-ai/blob/3763cd5592e3db9f0f4e885809d20ddc65f2f60f/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical on the archive and both integration tips. Its synthetic
  private-key opening marker has no key payload. Pattern scans are not
  exhaustive credential clearance.
- The draft records that source-checkout and linked-worktree activity checks
  passed. The original checkout was not available for independent inspection.
  The verification checkout started clean with no linked worktrees or Git
  locks. No checkout was relocated or retired, and implementation tests were
  not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag and never checks out
or runs archived code.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-690-trk-s4c2
  archive=refs/tags/archive/pr-690-trk-s4c2
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 2b6257617afae70412e637cfade03a8a9f3d4a11
  test "$(git rev-parse "$archive^{commit}")" = 3763cd5592e3db9f0f4e885809d20ddc65f2f60f
  test "$(git show -s --format=%P "$archive^{commit}")" = 3b1a10ac7557ba6d2bea88b35754a87020a2b56d
  test "$(git rev-parse "$archive^{tree}")" = 63decee44740d7dfb91de5396dc2ca18993cde3a
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
