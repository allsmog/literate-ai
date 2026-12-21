# PR #691: `qhtml14` history archive

[Draft PR #691](https://github.com/jordanhubbard/literate-ai/pull/691) preserves
`recovery/sparky-20261129/qhtml14` before the planned move to shared source
storage. The draft and branch
`preserve/sparky/20261214/recovery/sparky-20261129/qhtml14` point to the
original tip. The annotated tag `archive/pr-691-qhtml14` pins the same commit
and ancestry independently of the draft and branch. Do not rebase, squash,
or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/388f374a5c3fd878ad11bffd174faa9513fc5655) | `388f374a5c3fd878ad11bffd174faa9513fc5655` |
| Sole parent and merge base with both integration tips | `2f4faf253e135ff3b8e4f59512cbe874c30f64e0` |
| Complete tip tree | `55b6da9757baef4b844e38267704c4cb03a11a3c` |
| Annotated tag object | `cb45d9a45fce05812cfdba3a7d1b1fea5e79379b` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `cbadc9d0ef8c49d4e418c0536907645215138fa8` |

## Verification and limits

- The PR ref and preservation branch agreed with GitHub's commit metadata for
  the tip, parent, and tree. The archive was one commit ahead of both audited
  integration tips, 599 behind `main` and 648 behind vteam. `git cherry` found
  no patch-ID match in either integration history.
- Of 533 published branch heads and 512 published PR head refs, only the
  preservation branch, `review/recovered-html-tree`, and the two corresponding
  PR refs contained the exact commit. All four pointed directly to it.
  [PR #547](https://github.com/jordanhubbard/literate-ai/pull/547) closed without
  merging, so #691 is the open draft covering the exact snapshot. Related
  [PR #583](https://github.com/jordanhubbard/literate-ai/pull/583) landed in both
  integration histories. The sibling [PR #720](pr-720-qhtmlp14.md) has the same
  parent and 77 changed paths but differs on two of those paths. Neither is
  an identity match for #691.
- GitGuardian passed on the exact draft head. A bounded credential-pattern
  recheck rehashed and scanned one commit, 16 trees, and 77 blobs absent from
  both integration histories, plus 77 changed path names. It found no matches.
  The inherited [source-inventory rejection fixture](https://github.com/jordanhubbard/literate-ai/blob/388f374a5c3fd878ad11bffd174faa9513fc5655/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the tip, its parent, and both integration tips. Its
  private-key opening marker is a synthetic test input with no key payload.
  Pattern checks do not prove the absence of secrets.
- The draft records that checks passed on the source checkout and its linked
  worktrees. The original checkout was not available for an independent
  recheck. The verification checkout started clean with no linked worktrees
  and no index, packed-refs, or HEAD lock. No checkout was moved or retired,
  no archived code was executed, and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag without a checkout or
an alternate object store.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-691-qhtml14
  archive=refs/tags/archive/pr-691-qhtml14
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = cb45d9a45fce05812cfdba3a7d1b1fea5e79379b
  test "$(git rev-parse "$archive^{commit}")" = 388f374a5c3fd878ad11bffd174faa9513fc5655
  test "$(git show -s --format=%P "$archive^{commit}")" = 2f4faf253e135ff3b8e4f59512cbe874c30f64e0
  test "$(git rev-parse "$archive^{tree}")" = 55b6da9757baef4b844e38267704c4cb03a11a3c
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
