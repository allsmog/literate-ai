# PR #697: `mfollow` history archive

[Draft PR #697](https://github.com/jordanhubbard/literate-ai/pull/697) preserves
`recovery/sparky-20261129/mfollow` before the planned move to shared source
storage. The published branch
`preserve/sparky/20261214/recovery/sparky-20261129/mfollow` points to the
unchanged original tip. The annotated tag `archive/pr-697-mfollow` pins that
commit and its ancestry independently of the draft and branch. This is a
recovery snapshot, not a change to rebase, squash, or merge.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/52b843e1ddf21ec871a2f1647c24a67c7d2a8553) | `52b843e1ddf21ec871a2f1647c24a67c7d2a8553` |
| Sole parent | `ac2e88417a58fe0c2a1f4d318e3f7fb14811b1a1` |
| Tip tree | `920e68b64106be33ed46155c28bb60a9af4cb427` |
| Annotated tag object | `5d3dbd1d4d2b34e3a631545cefcc4ef932a53982` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `7dbce2815e808196507a354a45611e7f30d8cbcf` |

## Verification and limits

- The draft, its GitHub pull ref, and the published branch resolve to the
  original tip. A fresh non-shallow bare repository fetched only the tag,
  without an alternate object store. The tag, commit, parent, and tree IDs
  matched, and Git's connectivity check passed.
- The tip was 895 commits ahead of both audited integration tips,
  476 behind `main` and 519 behind vteam. Of 533 advertised branch heads and
  512 advertised pull request heads, only the preservation branch and PR #697
  contained the exact tip. The tip adds nine files and modifies 25 relative
  to its parent.
- [PR #497](https://github.com/jordanhubbard/literate-ai/pull/497) was closed
  as superseded, not merged. Its head contains the parent of the archived tip,
  not the tip itself. `git cherry` found no patch-ID match for the tip in
  either that review or audited `main`; this does not establish behavioral
  equivalence or supersession of individual changes.
- GitGuardian was neutral on the exact head because it could not complete
  scanning. An independent Gitleaks diff scan flagged only SHA-256 strings
  in checked-in evidence. A bounded object scan rehashed 895 commits, 6,236
  trees, and 5,572 blobs not reachable from either audited integration tip.
  The matches were test literals, test URLs on reserved hosts, evidence
  digests, and a standalone private-key opening marker with no key body in
  the static-intake rejection fixture. Neither scan establishes the absence
  of secrets.
- The draft records its original credential-pattern and source/linked-worktree
  activity checks. The original checkout was not available for an independent
  activity check; the verification checkout started clean with no linked
  worktrees. No checkout was moved or retired, no archived code was run, and
  implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the archive tag, not a
branch, and never checks out or executes archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-697-mfollow
  archive=refs/tags/archive/pr-697-mfollow
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 5d3dbd1d4d2b34e3a631545cefcc4ef932a53982
  test "$(git rev-parse "$archive^{commit}")" = 52b843e1ddf21ec871a2f1647c24a67c7d2a8553
  test "$(git show -s --format=%P "$archive^{commit}")" = ac2e88417a58fe0c2a1f4d318e3f7fb14811b1a1
  test "$(git rev-parse "$archive^{tree}")" = 920e68b64106be33ed46155c28bb60a9af4cb427
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
  git diff-tree --no-commit-id --name-status --no-renames -r "$archive^{commit}"
)
```
