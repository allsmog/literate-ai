# PR #700: `work/trk-deck4` history archive

[Draft PR #700](https://github.com/jordanhubbard/literate-ai/pull/700) preserves
`preserve/shutdown-20261209/6747dfbac9ba` and `work/trk-deck4` at their original
tip before the planned move to shared source storage. The published branch
`preserve/sparky/20261214/work/trk-deck4` and the annotated tag
`archive/pr-700-trk-deck4` retain that history unchanged. The tag keeps the
commit reachable independently of the draft and its branch. This is a recovery
snapshot, not a candidate to rebase, squash, or merge.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/6747dfbac9ba718597cb966ee9a8bcca1b4478ef) | `6747dfbac9ba718597cb966ee9a8bcca1b4478ef` |
| Parent | `bbc3e03994ec67baf8f218a4199056826385990e` |
| Tip tree | `3c8230f0499e809f64b1e9e09ca4c8716949f32e` |
| Annotated tag object | `bd2958cb661c71d9e0251fdd44f5485f92c20ebb` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `3b7f1b1fab1cc38aad00ad04e3c661e385fca033` |

## Verification and limits

- A fresh, non-shallow bare repository fetched only the published tag, without
  an alternate object store. Tag, commit, parent, and tree IDs matched, and
  `git fsck --connectivity-only` passed.
- The archive was 1,110 commits ahead of and 455 behind the audited `main`, and
  1,110 ahead of and 495 behind the audited vteam tip. Among 533 advertised
  branch heads and 512 advertised PR heads, only the preservation branch and
  PR #700 contained the exact tip. Six commits were exclusive to those two
  refs. Open draft [PR #690](https://github.com/jordanhubbard/literate-ai/pull/690)
  shares the parent of that six-commit range. Merged collateral PRs
  [#557](https://github.com/jordanhubbard/literate-ai/pull/557) and
  [#678](https://github.com/jordanhubbard/literate-ai/pull/678) cover related
  work, not the archive. `git cherry` found no patch-ID match on `main` for
  any of the six exclusive commits; this is not a check for behavioral equivalence.
- GitGuardian passed on the exact PR #700 head. A bounded credential-pattern
  recheck of the exclusive range rehashed and scanned 6 commits, 26 trees,
  and 19 blobs, including 342 members of 4 Office ZIP blobs. No patterns
  matched in that range. The source-inventory rejection fixture is shared with
  the audited `main`; separate inspection confirmed it contains only the
  opening private-key delimiter, with no key body. Pattern matching is not
  exhaustive credential clearance.
- The draft records that the original source and linked-worktree activity
  checks passed. The original checkout was unavailable for independent
  activity verification. The verification checkout started clean with no
  linked worktrees. No checkout was relocated or retired, no archived code was
  executed, and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the archive tag into a bare
repository and never checks out or runs archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-700-trk-deck4
  archive=refs/tags/archive/pr-700-trk-deck4
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = bd2958cb661c71d9e0251fdd44f5485f92c20ebb
  test "$(git rev-parse "$archive^{commit}")" = 6747dfbac9ba718597cb966ee9a8bcca1b4478ef
  test "$(git show -s --format=%P "$archive^{commit}")" = bbc3e03994ec67baf8f218a4199056826385990e
  test "$(git rev-parse "$archive^{tree}")" = 3c8230f0499e809f64b1e9e09ca4c8716949f32e
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
