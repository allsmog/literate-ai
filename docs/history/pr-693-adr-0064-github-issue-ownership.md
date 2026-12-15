# PR #693: ADR 0064 proposal history archive

[Draft PR #693](https://github.com/jordanhubbard/literate-ai/pull/693) preserves
`design/adr-0064-github-issue-ownership` before the planned move to shared
source storage. At verification, the original branch, the preservation branch
`preserve/sparky/20261214/design/adr-0064-github-issue-ownership`, and the draft
head all resolved to the original merge commit. The annotated tag
`archive/pr-693-adr-0064-github-issue-ownership` pins that commit and its full
ancestry independently of the branches and the draft. Do not rebase, squash,
or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/4350f552a8b82ebbf59f6514b25a473774e60b6d) | `4350f552a8b82ebbf59f6514b25a473774e60b6d` |
| First parent (proposal branch) | `cd1aa8e8114158d4a1fefbf1eb88f3c9298adfba` |
| Second parent (then-current `main`) | `32411a812e27b29495f9bb6d8f3e02073950941b` |
| Tip tree | `dcb85d70711ebd25fc60ace2b7e6f9f2ed54ef41` |
| Annotated tag object | `daa4363ba6152b5de526d6ed25c9a4ff4deb6c9d` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `31f58d031a2c915a44d5fdb0ef59772d7afd665f` |

## Verification and limits

- A fresh non-shallow bare repository fetched only the tag, with no alternate
  object store. The tag, commit, ordered parents, and tree matched, and Git
  connectivity passed.
- The archive was three commits ahead of each audited integration tip, 684
  behind `main` and 731 behind vteam. The second parent was the sole merge base
  in both comparisons. `git cherry` found no patch-ID matches for the two
  non-merge commits. The archive differs from its merge base in three
  documentation files.
- The original proposal [PR #326](https://github.com/jordanhubbard/literate-ai/pull/326)
  closed without merging at exactly the archive tip. GitHub associated all three
  archive-only commits with the open draft #693. The separately accepted ADR and
  its implementation landed in [PR #629](https://github.com/jordanhubbard/literate-ai/pull/629);
  that merge is in both audited integration histories. This archive retains the
  proposal history, not an alternate implementation to land.
- GitGuardian passed on the exact head. A bounded credential-pattern recheck
  rehashed and scanned the three commits, eleven trees, and seven blobs absent
  from both integration histories, including available path labels. It found no
  matches. The inherited [source-inventory rejection fixture](https://github.com/jordanhubbard/literate-ai/blob/4350f552a8b82ebbf59f6514b25a473774e60b6d/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the tip, both parents, and both integration tips. Its
  private-key opening marker has no key body; the credential-like literals are
  synthetic rejection inputs. This is not an exhaustive secret audit.
- The draft records passed source and linked-worktree activity checks. The
  original source checkout was not available for an independent recheck. The
  verification checkout started clean, with no linked worktrees or index,
  packed-refs, or HEAD lock. No checkout was relocated or retired. No archived
  code was run, and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag and does not check out
or execute archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-693-adr-0064-github-issue-ownership
  archive=refs/tags/archive/pr-693-adr-0064-github-issue-ownership
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = daa4363ba6152b5de526d6ed25c9a4ff4deb6c9d
  test "$(git rev-parse "$archive^{commit}")" = 4350f552a8b82ebbf59f6514b25a473774e60b6d
  test "$(git show -s --format=%P "$archive^{commit}")" = 'cd1aa8e8114158d4a1fefbf1eb88f3c9298adfba 32411a812e27b29495f9bb6d8f3e02073950941b'
  test "$(git rev-parse "$archive^{tree}")" = dcb85d70711ebd25fc60ace2b7e6f9f2ed54ef41
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparents %P%ntree %T%n%s' "$archive^{commit}"
)
```
