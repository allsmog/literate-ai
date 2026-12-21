# PR #699: `pidfix14` history archive

[Draft PR #699](https://github.com/jordanhubbard/literate-ai/pull/699) preserves
`recovery/sparky-20261129/pidfix14` before the planned move to shared source
storage. The published branch
`preserve/sparky/20261214/recovery/sparky-20261129/pidfix14` points to the original
commit. The annotated tag `archive/pr-699-pidfix14` keeps the same commit and
ancestry reachable independently of the draft and its branch. This is a
recovery snapshot, not a candidate to rebase, squash, or merge.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/5e258eb56e5816e5969989ddf8aacf5ebb114a85) | `5e258eb56e5816e5969989ddf8aacf5ebb114a85` |
| Sole parent and merge base with audited `main` | `6af7b7bd953c871c185b443c8176882aa7072ca3` |
| Tip tree | `fc52773cd5de1d9079cacdb42e162845b300dd86` |
| Annotated tag object | `42c0a101519886c458e62464452e3af166b8d59c` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `a0a51b0174f4ff9a81fdc28c82ffcbedfe06c5e4` |

## Verification and limits

- A fresh, non-shallow bare repository fetched only the published tag, without
  an alternate object store. The tag, commit, parent, and tree IDs matched, and
  Git's object connectivity check passed.
- The snapshot was one commit ahead of and 580 behind the audited `main`, and
  one ahead of and 621 behind the audited vteam tip. Among 533 advertised
  branch heads and 512 advertised pull request heads, only the preservation
  branch and PR #699 contained the exact snapshot.
- Merged [PR #553](https://github.com/jordanhubbard/literate-ai/pull/553) and
  [PR #727](https://github.com/jordanhubbard/literate-ai/pull/727) cover related
  identity-history work. Neither contains the snapshot or matches its patch ID
  (`git cherry` against each review head and `main`). That is not a claim
  about behavioral equivalence.
- GitGuardian passed on the exact PR #699 head. A bounded credential-pattern
  recheck rehashed and scanned the one commit, nine trees, and five blobs
  reachable from the snapshot but not from the audited `main`; no patterns
  matched. The inherited source-inventory rejection fixture was byte-identical
  to `main`. It contains a private-key opening marker, not a key body.
  Pattern matching does not prove the absence of secrets.
- The draft records that source and linked-worktree activity checks passed.
  The original checkout was unavailable for an independent activity check.
  The verification checkout started clean with no linked worktrees. No
  checkout was relocated or retired, no archived code was executed, and
  implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the archive tag into a bare
repository and never checks out or runs archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-699-pidfix14
  archive=refs/tags/archive/pr-699-pidfix14
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 42c0a101519886c458e62464452e3af166b8d59c
  test "$(git rev-parse "$archive^{commit}")" = 5e258eb56e5816e5969989ddf8aacf5ebb114a85
  test "$(git show -s --format=%P "$archive^{commit}")" = 6af7b7bd953c871c185b443c8176882aa7072ca3
  test "$(git rev-parse "$archive^{tree}")" = fc52773cd5de1d9079cacdb42e162845b300dd86
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
