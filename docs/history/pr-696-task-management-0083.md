# PR #696: Task management design history archive

[Draft PR #696](https://github.com/jordanhubbard/literate-ai/pull/696) preserves
`design/task-management-0083` before the planned move to shared source storage.
The original-named branch and the preservation branch
`preserve/sparky/20261214/design/task-management-0083` point to the unchanged
original tip. The annotated tag `archive/pr-696-task-management-0083` keeps the
same tip and both parents reachable independent of the draft and its branches.
This is a recovery snapshot, not a change to rebase, squash, or merge.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/4dbe4dbe183c6fc9b5b1766a1511b050c7b3808e) | `4dbe4dbe183c6fc9b5b1766a1511b050c7b3808e` |
| First parent (original design commit) | `e7945433391944d89cf7571c22dec99aeedb212e` |
| Second parent (main at the time of synchronization) | `4afcdd1bbf73836d5d21f3fa282038b59552aa72` |
| Tip tree | `a1dfa6db88dd16027e90025a9cda76e4eb52369f` |
| Annotated tag object | `137be6a75fbeb11f9a4c44853df2314cc57dfaa2` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `677f97885abc7fc946f5a702c75f613d16ad7cd9` |

## Verification and limits

- The draft, its GitHub pull ref, and both branch heads resolve to the same tip.
  A fresh non-shallow bare repository fetched only the tag, with no alternate
  object store. The tag, commit, ordered parents, and tree IDs matched, and
  Git's connectivity check passed.
- The archive was two commits ahead of both audited integration tips, 449
  behind `main` and 493 behind the vteam branch. [PR #526](https://github.com/jordanhubbard/literate-ai/pull/526)
  reviewed this exact tip and closed without merging. [PR #635](https://github.com/jordanhubbard/literate-ai/pull/635)
  implemented ADR 0083 separately and merged into `main`. Neither archived
  commit is in the ancestry of that implementation head or the audited
  integration tips. `git cherry` found no patch-ID match for the original
  non-merge design commit in those histories; it does not evaluate the sync
  merge or establish whether the reviewed implementation is behaviorally equivalent.
- GitGuardian passed on the draft head. A Gitleaks diff scan of the two archive
  commits and a separate rehash and scan of the 13 archive-only objects (two
  commits, seven trees, four blobs) found no credential-pattern matches. The
  archived [source-inventory rejection fixture](https://github.com/jordanhubbard/literate-ai/blob/4dbe4dbe183c6fc9b5b1766a1511b050c7b3808e/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical to the audited `main` version. Its private-key value was
  reviewed explicitly: it contains the opening marker only, with no key body,
  and the test expects sensitive classification. Pattern scans do not prove
  the absence of secrets.
- The draft records that the original source and linked-worktree activity
  checks passed. The original checkout was unavailable for an independent
  recheck; the verification checkout was clean with no linked worktrees. No
  checkout was moved or retired, no archived code was run, and implementation
  tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag and does not check out
or execute any archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-696-task-management-0083
  archive=refs/tags/archive/pr-696-task-management-0083
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 137be6a75fbeb11f9a4c44853df2314cc57dfaa2
  test "$(git rev-parse "$archive^{commit}")" = 4dbe4dbe183c6fc9b5b1766a1511b050c7b3808e
  test "$(git show -s --format=%P "$archive^{commit}")" = 'e7945433391944d89cf7571c22dec99aeedb212e 4afcdd1bbf73836d5d21f3fa282038b59552aa72'
  test "$(git rev-parse "$archive^{tree}")" = a1dfa6db88dd16027e90025a9cda76e4eb52369f
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
  git diff --name-status "$archive^2" "$archive^{commit}"
)
```
