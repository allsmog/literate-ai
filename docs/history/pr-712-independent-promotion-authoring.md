# PR #712: Independent promotion authoring history archive

[Draft PR #712](https://github.com/jordanhubbard/literate-ai/pull/712) preserves
`design/independent-promotion-authoring` from before the planned move to shared
source storage. The original-name branch, preservation branch
`preserve/sparky/20261214/design/independent-promotion-authoring`, and PR head
all point to the same original commit. The annotated tag
`archive/pr-712-independent-promotion-authoring` pins those commits independently
of the draft and its branches. Use this archive for recovery, not for landing
the superseded design.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/9a9d2489095b49b2382e1af49b3a5a8e53af3aff) | `9a9d2489095b49b2382e1af49b3a5a8e53af3aff` |
| Sole parent (first archived commit) | `5c49ea86bb56f78f6faa56e46542fbdc55ef28f1` |
| Archive base (parent of the first archived commit) | `bc7e56f06ef9bad7b34ab9bd351c93df3c02c470` |
| Tip tree | `8bc12b8683a613e793f4d212e98ee2b32885ee8b` |
| Audited main tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |

## Verification and limits

- Git connectivity passed in a non-shallow checkout. The original tip commit
  and tree rehashed to the expected IDs. The archive base was the sole merge
  base with the audited `main` tip; the two archived commits were absent from
  both `main` and `vteam/literate-ai-work` by exact ancestry.
- The draft records a broader audit of open and merged review coverage.
  GitHub's associated-PR lookup for the exact tip returned only draft #712.
  The topic was implemented separately in [PR #640](https://github.com/jordanhubbard/literate-ai/pull/640),
  which is reachable from the audited `main`; that is not a merge of this archive.
- GitGuardian passed on the draft. A bounded credential-pattern recheck of
  two commit messages, 16 Git object path labels, and six distinct blobs
  reachable from the archive but not from the audited `main` found no matches.
  The inherited source-inventory rejection fixture was unchanged from the
  archive base and contains only a private-key header marker, not key material.
  These checks do not prove absence of all secrets.
- The draft records successful checks of the original source checkout and
  linked-worktree activity. The original checkout was not available for
  independent inspection; the audit checkout started clean and had no linked
  worktrees. No checkout was moved or retired, no archived code was run, and
  implementation tests were not rerun.

## Inspect without changing your checkout

Run from a non-shallow clone with the project remote configured as `origin`:

```sh
(
  set -e
  test "$(git rev-parse --is-shallow-repository)" = false
  git fetch origin tag archive/pr-712-independent-promotion-authoring
  archive=refs/tags/archive/pr-712-independent-promotion-authoring
  base=bc7e56f06ef9bad7b34ab9bd351c93df3c02c470
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive^{commit}")" = 9a9d2489095b49b2382e1af49b3a5a8e53af3aff
  test "$(git rev-parse "$archive^1")" = 5c49ea86bb56f78f6faa56e46542fbdc55ef28f1
  test "$(git rev-parse "$archive~2")" = "$base"
  test "$(git rev-parse "$archive^{tree}")" = 8bc12b8683a613e793f4d212e98ee2b32885ee8b
  test "$(git rev-list --count "$base..$archive")" = 2
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager log --oneline "$base..$archive"
)
```
