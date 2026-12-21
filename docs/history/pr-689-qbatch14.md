# PR #689: `qbatch14` history archive

[Draft PR #689](https://github.com/jordanhubbard/literate-ai/pull/689) preserves
`recovery/sparky-20261129/qbatch14` before the planned move to shared source
storage. The draft and branch
`preserve/sparky/20261214/recovery/sparky-20261129/qbatch14` point to the
original tip. The annotated tag `archive/pr-689-qbatch14` pins the same commit
and ancestry independently of the draft and branch. Do not rebase, squash, or
merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/352736bffda087ff0f59c0ef4755d155af6e9acf) | `352736bffda087ff0f59c0ef4755d155af6e9acf` |
| Sole parent and merge base with both integration tips | `2f4faf253e135ff3b8e4f59512cbe874c30f64e0` |
| Complete tip tree | `79ffc5b5af3a132d669eaee004b3d7f44fa84aa9` |
| Annotated tag object | `ddf82667a858385ba1d2584882d879bef7be2d38` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `a0af1844e5060f3505fd0783aeca0d3a80c79c2b` |

## Verification and limits

- The published draft ref, preservation branch, and GitHub commit metadata
  agreed on the tip, parent, and tree. The archive is one commit ahead of both
  audited integration tips, 599 behind `main` and 650 behind vteam. `git cherry`
  found no matching patch ID in either integration history.
- Of 533 advertised branch heads and 512 advertised PR head refs, only the
  preservation branch and PR #689 contained the exact tip or had the same tip
  tree. The snapshot modifies the active roadmap and adds the native Linux OCI
  stream/deadline probe record. Related [PR #369](https://github.com/jordanhubbard/literate-ai/pull/369)
  landed in both integration histories, but its published probe record differs
  from this snapshot. The merged review is not a substitute for the archive.
- GitGuardian passed on the draft head. A local credential-pattern recheck
  rehashed and scanned one exclusive commit, four trees, two blobs, and two
  changed path names without a match. The inherited [credential rejection
  fixture](https://github.com/jordanhubbard/literate-ai/blob/352736bffda087ff0f59c0ef4755d155af6e9acf/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the archive, its parent, and both integration tips. Its
  synthetic private-key opening marker has no key payload. These pattern
  checks do not prove the absence of secrets.
- The draft records that the original source and linked-worktree activity
  checks passed. The original checkout was not available for independent
  inspection. The verification checkout started clean with no linked worktrees
  or Git locks. No checkout was relocated or retired, no archived code was
  executed, and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag without a checkout or
an alternate object store.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-689-qbatch14
  archive=refs/tags/archive/pr-689-qbatch14
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = ddf82667a858385ba1d2584882d879bef7be2d38
  test "$(git rev-parse "$archive^{commit}")" = 352736bffda087ff0f59c0ef4755d155af6e9acf
  test "$(git show -s --format=%P "$archive^{commit}")" = 2f4faf253e135ff3b8e4f59512cbe874c30f64e0
  test "$(git rev-parse "$archive^{tree}")" = 79ffc5b5af3a132d669eaee004b3d7f44fa84aa9
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
