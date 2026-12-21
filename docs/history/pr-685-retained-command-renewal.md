# PR #685: retained command renewal history archive

[Draft PR #685](https://github.com/jordanhubbard/literate-ai/pull/685) preserves
`design/retained-command-renewal` before the planned move to shared source
storage. The annotated tag `archive/pr-685-retained-command-renewal` pins the
original commit and its history independently of the draft and its branch
`preserve/sparky/20261214/design/retained-command-renewal`. This is an archive of
an earlier proposal, not a change to land. Do not rebase, squash, or merge the
draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/221f86af737bea7bfa7fa49ab8cf348edb39c794) | `221f86af737bea7bfa7fa49ab8cf348edb39c794` |
| Tip parent | `bc7e56f06ef9bad7b34ab9bd351c93df3c02c470` |
| Complete tip tree | `72ea606d1b4f4e4dacb629b147706f363b29a3da` |
| Annotated tag object | `9b1d31f1412340dfdeed1e86c9e191d53c5f6bfe` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `bd46801db804a8f4eeb3021d2ffd672afe8cf649` |

## Verification and limits

- GitHub commit metadata agreed with an independent non-shallow bare fetch on
  the tip, parent, and tree. The original branch, preservation branch, and
  draft head all resolved to the same tip. The tip has 1,137 reachable commits;
  `git fsck --full` passed without an alternate object store.
- The draft is one commit ahead of both audited integration tips, 574 behind
  `main` and 629 behind vteam. `git cherry` found no equivalent patch in either
  history. Of 533 advertised branch heads and 512 PR heads, only the original
  branch, the preservation branch, [PR #382](https://github.com/jordanhubbard/literate-ai/pull/382),
  and the archival draft pointed directly to the original tip. #382 closed
  without merging. [PR #631](https://github.com/jordanhubbard/literate-ai/pull/631)
  merged the later ADR 0070 implementation into both audited histories; the
  accepted ADR is not byte-identical to the proposal. Its merge is not a
  substitute for preserving this commit.
- GitGuardian passed on the draft. Applying the project's ten static intake
  credential patterns to the objects absent from both audited integration
  histories (one commit, five trees, and three blobs) and all three changed
  paths found no matches. All nine object IDs were recomputed. The inherited
  [credential rejection fixture](https://github.com/jordanhubbard/literate-ai/blob/221f86af737bea7bfa7fa49ab8cf348edb39c794/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the tip, its parent, and both integration tips. Its
  synthetic private-key opening marker has no key payload. Pattern checks do
  not prove the absence of secrets.
- The draft reports passing source and linked-worktree activity checks. This
  audit did not inspect the original source checkout. The verification checkout
  started clean with no linked worktrees or Git lock files. No checkout was
  moved or retired, no archived code was executed, and implementation tests
  were not rerun.

## Verify recovery without a checkout

Fetch the tag and its reachable history into a fresh bare repository. This does
not switch branches or run any code from the archived commit.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  repo=$(mktemp -d)
  tag=archive/pr-685-retained-command-renewal
  archive=refs/tags/$tag
  git -C "$repo" init --bare --quiet
  git -C "$repo" fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag "$tag"
  test "$(git -C "$repo" for-each-ref --format='%(refname)')" = "$archive"
  test "$(git -C "$repo" rev-parse --is-shallow-repository)" = false
  test ! -e "$repo/objects/info/alternates"
  test "$(git -C "$repo" cat-file -t "$archive")" = tag
  test "$(git -C "$repo" rev-parse "$archive")" = 9b1d31f1412340dfdeed1e86c9e191d53c5f6bfe
  test "$(git -C "$repo" rev-parse "$archive^{commit}")" = 221f86af737bea7bfa7fa49ab8cf348edb39c794
  test "$(git -C "$repo" show -s --format=%P "$archive^{commit}")" = bc7e56f06ef9bad7b34ab9bd351c93df3c02c470
  test "$(git -C "$repo" rev-parse "$archive^{tree}")" = 72ea606d1b4f4e4dacb629b147706f363b29a3da
  test "$(git -C "$repo" rev-list --count "$archive^{commit}")" = 1137
  git -C "$repo" fsck --full --no-dangling --no-reflogs "$archive"
  printf 'Verified archive in %s\n' "$repo"
)
```
