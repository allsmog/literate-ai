# PR #704: `fix/cuda-source-signals` history archive

[Draft PR #704](https://github.com/jordanhubbard/literate-ai/pull/704) and the
branch `preserve/sparky/20261214/fix/cuda-source-signals` retain the exact tip
of the original `fix/cuda-source-signals` and
`preserve/shutdown-20261209/7305daf1808a` refs from before the planned move to
shared source storage. The annotated tag `archive/pr-704-cuda-source-signals`
pins that history independently of the branch and draft. Do not rebase, squash,
or merge the draft as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/7305daf1808a4c93117f74c474e16cd6143751a7) | `7305daf1808a4c93117f74c474e16cd6143751a7` |
| Sole parent | `8489a4c4b83bfba4928ede023a7d233d360c4d7d` |
| Tip tree | `cca2223d4e0f7ca7664ad543ae30140351a4d0f0` |
| Annotated tag object | `52967bdb8dccbe813a85ea003e7e55c18cc12872` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip | `3c9c41eb2ccf8350ad1d150d93f633324a78ed3d` |

## Verification and limits

- A fresh bare repository fetched only the published tag, with no shallow
  boundary or alternate object store. The tag, commit, parent, and tree IDs
  matched, and Git connectivity passed.
- The archived tip was one commit ahead of and 556 behind the audited `main`,
  and one ahead of and 592 behind the audited vteam branch. Of 532 advertised
  branch heads and 511 advertised pull request heads, only the preservation
  branch and PR #704 contained the exact tip. Only that one commit was exclusive
  to those refs in the audit.
- Related CUDA changes landed through [PR #543](https://github.com/jordanhubbard/literate-ai/pull/543)
  (rebased from [PR #398](https://github.com/jordanhubbard/literate-ai/pull/398))
  and [PR #587](https://github.com/jordanhubbard/literate-ai/pull/587). These
  overlap in subject but do not retain the exact commit; the audit does not
  claim behavioral or patch equivalence.
- GitGuardian passed on the draft. A bounded credential-pattern recheck
  rehashed one exclusive commit, nine trees, and six blobs and scanned their
  full bytes, 14 object path labels, and six changed paths. The sole match was
  a synthetic credential marker in the CUDA inventory test for sensitive-file
  exclusion, with no real credential identified. A pattern scan is not
  exhaustive credential clearance.
- The draft records that the source and linked-worktree activity checks passed.
  The original checkout was unavailable for independent activity verification;
  the verification checkout started clean and had no linked worktrees. No
  checkout was relocated or retired, no archived code was executed, and
  implementation tests were not rerun.

## Verify recovery without a checkout

Run this in a new, empty directory. It fetches only the archive tag into a bare
repository and does not check out or execute archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-704-cuda-source-signals
  archive=refs/tags/archive/pr-704-cuda-source-signals
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 52967bdb8dccbe813a85ea003e7e55c18cc12872
  test "$(git rev-parse "$archive^{commit}")" = 7305daf1808a4c93117f74c474e16cd6143751a7
  test "$(git show -s --format=%P "$archive^{commit}")" = 8489a4c4b83bfba4928ede023a7d233d360c4d7d
  test "$(git rev-parse "$archive^{tree}")" = cca2223d4e0f7ca7664ad543ae30140351a4d0f0
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
