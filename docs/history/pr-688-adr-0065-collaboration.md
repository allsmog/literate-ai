# PR #688: ADR 0065 collaboration history archive

[Draft PR #688](https://github.com/jordanhubbard/literate-ai/pull/688) preserves
`design/adr-0065-collaboration` before the planned move to shared source storage.
The annotated tag `archive/pr-688-adr-0065-collaboration` pins the exact tip
and both parents independently of the draft and the preservation branch
`preserve/sparky/20261214/design/adr-0065-collaboration`. This is an archive,
not a change to land. Do not rebase, squash, or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/2e7fc4096905f1b9a081399149910e394e34b1f8) | `2e7fc4096905f1b9a081399149910e394e34b1f8` |
| First parent (original ADR proposal) | `bde80f0473dcf4fa2cb842588987631899c42379` |
| Second parent (shared merge base) | `32411a812e27b29495f9bb6d8f3e02073950941b` |
| Complete tip tree | `d7f45d99e3e24a4231bb490418c54c10c9774f0c` |
| Annotated tag object | `1b586f0ee18e233b9fab7fd7264869b65cdf81b2` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `020a2cac4cbaa87f8802d563a5a2ce4eac929c2f` |

## Verification and limits

- The preservation branch, draft ref, and GitHub commit metadata agreed on the
  tip, ordered parents, and tree. The archive is two commits ahead of both
  audited integration tips, 684 behind `main` and 736 behind vteam. `git cherry`
  found no equivalent patch for the original proposal in either integration
  history; the merge commit was checked by exact ancestry and tree identity.
- Of 533 advertised branch heads and 512 advertised PR head refs, only the
  original and preservation branches and PRs [#334](https://github.com/jordanhubbard/literate-ai/pull/334)
  and [#688](https://github.com/jordanhubbard/literate-ai/pull/688) contained the
  original commits or had the same tip tree. #334 was closed without merging.
  [PR #632](https://github.com/jordanhubbard/literate-ai/pull/632) landed the
  later ADR implementation in both audited histories, but its accepted ADR is
  not byte-identical to the archived proposal and neither history contains
  the original tip. The merged implementation is not a substitute for this archive.
- GitGuardian passed on the draft. A local credential-pattern recheck used
  the project's static intake patterns on two exclusive commits, seven trees,
  five blobs, and three changed paths; no matches were found. All fourteen Git
  object IDs were recomputed. The inherited [rejection-test fixture](https://github.com/jordanhubbard/literate-ai/blob/2e7fc4096905f1b9a081399149910e394e34b1f8/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the tip, both parents, and both integration tips. Its
  synthetic private-key opening marker has no key payload. These checks do not
  prove the absence of secrets.
- The draft reports that the original source and linked-worktree activity checks
  passed. The original checkout was not available for independent inspection.
  The verification checkout started clean with no linked worktrees or Git locks.
  No checkout was moved or retired, no archived code was executed, and
  implementation tests were not rerun.

## Verify recovery without a checkout

This fetches only the tag into a new bare repository with no alternate object
store. It checks the tag, tip, ordered parents, tree, and object connectivity.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  repo=$(mktemp -d)
  git -C "$repo" init --bare --quiet
  git -C "$repo" fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-688-adr-0065-collaboration
  archive=refs/tags/archive/pr-688-adr-0065-collaboration
  test "$(git -C "$repo" for-each-ref --format='%(refname)')" = "$archive"
  test "$(git -C "$repo" rev-parse --is-shallow-repository)" = false
  test ! -e "$repo/objects/info/alternates"
  test "$(git -C "$repo" cat-file -t "$archive")" = tag
  test "$(git -C "$repo" rev-parse "$archive")" = 1b586f0ee18e233b9fab7fd7264869b65cdf81b2
  test "$(git -C "$repo" rev-parse "$archive^{commit}")" = 2e7fc4096905f1b9a081399149910e394e34b1f8
  test "$(git -C "$repo" show -s --format=%P "$archive^{commit}")" = \
    'bde80f0473dcf4fa2cb842588987631899c42379 32411a812e27b29495f9bb6d8f3e02073950941b'
  test "$(git -C "$repo" rev-parse "$archive^{tree}")" = d7f45d99e3e24a4231bb490418c54c10c9774f0c
  git -C "$repo" fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git -C "$repo" --no-pager show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
