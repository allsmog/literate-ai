# PR #695: Native root repair design history archive

[Draft PR #695](https://github.com/jordanhubbard/literate-ai/pull/695) preserves
`design/native-root-repair` before the planned move to shared source storage.
The original-named branch, the preservation branch
`preserve/sparky/20261214/design/native-root-repair`, and the draft's pull ref
all point to the unchanged original tip. The annotated tag
`archive/pr-695-native-root-repair` pins that history independently of the
branches and draft. Do not rebase, squash, or merge the draft for preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/4bebbf31ad1c04bd5a2cdf5fff8eb536f4815e25) | `4bebbf31ad1c04bd5a2cdf5fff8eb536f4815e25` |
| Sole parent | `2260b281eb9e23e63974aa7409317c9a0918c5d7` |
| Tip tree | `3adf12bb5c2578a388bf01b860437267410cf12c` |
| Annotated tag object | `2e439119c72c61ca07fb384ed9e0f4bfda7f2b95` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip (before this record) | `ea52224783a55e1c60338fc35f6936a503d8732a` |

## Verification and limits

- A fresh, non-shallow bare repository fetched only the tag, with no other refs
  or alternate object store. The tag object, commit, parent, and tree IDs all
  matched, and Git connectivity passed.
- The original tip was one commit ahead of each audited integration tip, 541
  behind `main` and 586 behind the vteam branch. Its parent is in both histories.
  [PR #409](https://github.com/jordanhubbard/literate-ai/pull/409) closed without
  merging at the exact archive tip. [PR #637](https://github.com/jordanhubbard/literate-ai/pull/637)
  implemented the accepted [ADR 0087](../decisions/0087-native-root-acceptance-repair.md)
  separately, and its merge is in both integration histories. The archived
  proposal used the number 0073; it is not the current ADR 0073. The archive
  commit is not an ancestor of either integration tip or the implementation PR
  head. `git cherry` found no matching patch in those histories; that does not
  establish behavioral equivalence or its absence.
- GitGuardian passed on the draft head. A bounded recheck rehashed and scanned
  the one archive-only commit, five trees, and four blobs, their available path
  labels, and the archive diff. It found no credential-pattern matches. The
  inherited [source-inventory rejection fixture](https://github.com/jordanhubbard/literate-ai/blob/4bebbf31ad1c04bd5a2cdf5fff8eb536f4815e25/tests/critical/test_source_inventory_credentials.py#L28-L46)
  is byte-identical at the tip, its parent, and the audited `main`. The fixture's
  private-key string is an opening marker only; there is no key body, and the
  test expects sensitive classification. This is not an exhaustive secret audit.
- The draft records that the original source and linked-worktree activity
  checks passed. The original checkout was unavailable for an independent
  recheck. The verification checkout started clean with no linked worktrees or
  Git index, ref-packing, or HEAD lock present. No checkout was moved or retired,
  no archived code was run, and implementation tests were not rerun.

## Verify recovery without a checkout

Run in a new, empty directory. This fetches only the tag and does not check out
or execute archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-695-native-root-repair
  archive=refs/tags/archive/pr-695-native-root-repair
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 2e439119c72c61ca07fb384ed9e0f4bfda7f2b95
  test "$(git rev-parse "$archive^{commit}")" = 4bebbf31ad1c04bd5a2cdf5fff8eb536f4815e25
  test "$(git show -s --format=%P "$archive^{commit}")" = 2260b281eb9e23e63974aa7409317c9a0918c5d7
  test "$(git rev-parse "$archive^{tree}")" = 3adf12bb5c2578a388bf01b860437267410cf12c
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
