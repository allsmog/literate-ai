# PR #682: S4d consumer-hint history archive

[Draft PR #682](https://github.com/jordanhubbard/literate-ai/pull/682) preserves
`work/s4d-consumer-hint` from before the planned move to shared source storage.
The draft head and published branch,
`preserve/sparky/20261214/work/s4d-consumer-hint`, retain the original history
unchanged. The annotated tag `archive/pr-682-s4d-consumer-hint` pins the same
commit independently of the draft and branch. This is a recovery archive, not
an implementation PR to rebase, squash, or merge.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/079a1fc8b658b476bdeef9574f00db386c8788dc) | `079a1fc8b658b476bdeef9574f00db386c8788dc` |
| Tip tree | `103971cd9a014ec910c00c35579b8145097c7e02` |
| Tip's sole parent | `6591e59d58f75f640972dc7ff3d42c3b4545e38e` |
| Parent of the older archive-exclusive commit | `422f868ad798c212696db807a5f0a78ea358fc95` |
| Annotated tag object | `8417d0de4c3254314a433692c50a2331aa1c6bf8` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `809a65b617634de1895311a64b430a3e61b6c407` |

## Verification and limits

- A non-shallow bare fetch agreed with GitHub on the tip, parent, and tree.
  The archive has 2,558 reachable commits. It is 1,303 commits ahead of the
  audited `main` tip and 455 behind it. Those counts are not a count of unique
  work.
- Across 533 branch heads and 512 PR heads, including 417 open or merged
  reviews, only the preservation branch and draft #682 contained the exact
  tip. The newest two commits were reachable only through those two refs in
  the audit, and their combined diff changes 13 paths. Related archives
  [#710](pr-710-s4d-consumer-hint-2.md), [#713](pr-713-s4d-consumer-hint-3.md),
  and [#718](pr-718-s4d-consumer-hint-4.md) share earlier history but do not
  contain either commit. Exact ancestry does not establish patch equivalence.
- The draft records the publication-time credential scan, and GitGuardian
  passed. A bounded recheck used the ten static-intake credential patterns and
  rehashed all 27 archive-exclusive objects (two commits, 12 trees, 13 blobs).
  It found no matches in those objects, their 23 path labels, or the 13 changed
  path names. The inherited [rejection-test fixture](https://github.com/jordanhubbard/literate-ai/blob/079a1fc8b658b476bdeef9574f00db386c8788dc/tests/critical/test_source_inventory_credentials.py#L28-L46)
  was byte-identical to the archive baseline. Its key-shaped value is an
  opening marker with no key payload. These checks do not prove that the
  entire history is free of credentials.
- The draft records passing source and linked-worktree activity checks. The
  original checkout was unavailable for independent inspection. The audit
  checkout started clean, with no linked worktrees or Git lock files. No
  checkout was moved or retired, no archived code was executed, and
  implementation tests were not rerun.

## Verify recovery without changing your checkout

The following fetches only the archive tag and its history into a fresh bare
repository. The final log shows the two archive-exclusive commits.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  repo=$(mktemp -d)
  tag=archive/pr-682-s4d-consumer-hint
  archive=refs/tags/$tag
  baseline=422f868ad798c212696db807a5f0a78ea358fc95
  git -C "$repo" init --bare --quiet
  git -C "$repo" fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag "$tag"
  test "$(git -C "$repo" for-each-ref --format='%(refname)')" = "$archive"
  test "$(git -C "$repo" rev-parse --is-shallow-repository)" = false
  test ! -e "$repo/objects/info/alternates"
  test "$(git -C "$repo" cat-file -t "$archive")" = tag
  test "$(git -C "$repo" rev-parse "$archive")" = 8417d0de4c3254314a433692c50a2331aa1c6bf8
  tip=$(git -C "$repo" rev-parse "$archive^{commit}")
  test "$tip" = 079a1fc8b658b476bdeef9574f00db386c8788dc
  test "$(git -C "$repo" rev-parse "$tip^{tree}")" = 103971cd9a014ec910c00c35579b8145097c7e02
  parent=$(git -C "$repo" show -s --format=%P "$tip")
  test "$parent" = 6591e59d58f75f640972dc7ff3d42c3b4545e38e
  test "$(git -C "$repo" show -s --format=%P "$parent")" = "$baseline"
  test "$(git -C "$repo" rev-list --count "$tip")" = 2558
  test "$(git -C "$repo" rev-list --count "$baseline..$tip")" = 2
  git -C "$repo" fsck --full --no-dangling --no-reflogs "$archive"
  git -C "$repo" --no-pager log --oneline "$baseline..$tip"
  printf 'Verified archive in %s\n' "$repo"

  # Optional: recreate the original local branch in the bare recovery repository.
  # git -C "$repo" branch work/s4d-consumer-hint "$tip"
)
```
