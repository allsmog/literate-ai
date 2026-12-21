# PR #694: `qrec14` history archive

[Draft PR #694](https://github.com/jordanhubbard/literate-ai/pull/694) preserves
`recovery/sparky-20261129/qrec14` before the planned move to shared source
storage. The archive branch
`preserve/sparky/20261214/recovery/sparky-20261129/qrec14` and the draft's pull
ref point to the original tip. The annotated tag `archive/pr-694-qrec14` pins
that commit and its ancestry independently of the branch and draft. Do not
rebase, squash, or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/43833825025dbfe4c0b2e102c7ff947fbda9a14d) | `43833825025dbfe4c0b2e102c7ff947fbda9a14d` |
| Sole parent | `9732a114a48d19aa279654f414d278784b7e72b5` |
| Tip tree | `b1a3afffd9e5cf875bd8ba6e740a4242a197f64d` |
| Annotated tag object | `cde5114ba96ca48d96925a1e4ae48fd653152e19` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `12e794c871a05eb93ef9fb7227093fc9777669a7` |

## Verification and limits

- A fresh, non-shallow bare repository fetched only the tag, with no alternate
  object store. The tag, commit, parent, and tree IDs matched, and Git
  connectivity passed.
- The archive was 12 commits ahead of each audited integration tip, 596 behind
  `main` and 642 behind vteam. Both comparisons had the same two merge bases:
  `382cf69ceeb4f4460330d63dae311d9f799ba9d5` and
  `2f4faf253e135ff3b8e4f59512cbe874c30f64e0`. The tip changes six files relative
  to its parent. `git cherry` found no patch-ID match for the nine non-merge
  commits in either integration history; that does not establish whether
  later implementations are behaviorally equivalent.
- [PR #359](https://github.com/jordanhubbard/literate-ai/pull/359) closed
  without merging at the parent of the recovery snapshot. The head of
  [PR #360](https://github.com/jordanhubbard/literate-ai/pull/360) is one of
  the merge bases; its separate merge is in both integration histories.
  GitHub's commit-to-PR lookup associated each of the 12 archive-only commits
  with the open draft #694.
- GitGuardian passed on the exact draft head. A bounded credential-pattern
  recheck rehashed and scanned 12 commits, 93 trees, and 68 blobs absent from
  both integration histories, including available path labels. It found no
  matches in those objects. The inherited [source-inventory rejection fixture](https://github.com/jordanhubbard/literate-ai/blob/43833825025dbfe4c0b2e102c7ff947fbda9a14d/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the tip, its parent, and both audited integration tips.
  Its private-key opening marker has no key body, and the credential-like
  literals are synthetic rejection inputs. This is not an exhaustive secret
  audit.
- The draft records that the source and linked-worktree activity checks
  passed. The original source checkout was unavailable for an independent
  recheck. The verification checkout started clean with no linked worktrees
  and no index, packed-refs, or HEAD lock. No checkout was moved or retired,
  no archived code was run, and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag and does not check out
or execute archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-694-qrec14
  archive=refs/tags/archive/pr-694-qrec14
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = cde5114ba96ca48d96925a1e4ae48fd653152e19
  test "$(git rev-parse "$archive^{commit}")" = 43833825025dbfe4c0b2e102c7ff947fbda9a14d
  test "$(git show -s --format=%P "$archive^{commit}")" = 9732a114a48d19aa279654f414d278784b7e72b5
  test "$(git rev-parse "$archive^{tree}")" = b1a3afffd9e5cf875bd8ba6e740a4242a197f64d
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
