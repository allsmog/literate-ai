# PR #703: `work/agent-context-audit` history archive

[Draft PR #703](https://github.com/jordanhubbard/literate-ai/pull/703) and the
branch `preserve/sparky/20261214/work/agent-context-audit` retain the exact tip
of the original `preserve/shutdown-20261209/720c1a2cdd53` and
`work/agent-context-audit` refs from before the planned move to shared source
storage. The annotated tag `archive/pr-703-agent-context-audit` pins the same
history independently of the branch and draft. This is a recovery snapshot;
do not rebase, squash, or merge the draft as part of preservation.

| Identity | Git object |
| --- | --- |
| [Original tip](https://github.com/jordanhubbard/literate-ai/commit/720c1a2cdd53e6b6481f1a58669f55da9070968b) | `720c1a2cdd53e6b6481f1a58669f55da9070968b` |
| Sole parent | `b749c7160831c7e9285dacda3420b91a05107908` |
| Tip tree | `9dfa4c6eadca96549acf631df8c20206efccf570` |
| Annotated tag object | `12ee8b42620aec4609f7aedab994d070d9c53912` |
| Audited `main` tip | `a59e786376e9cdcd4cd37866b86a4b1f4ad69470` |
| Audited `vteam/literate-ai-work` tip | `2a8ac53e55484b79adbb9287992f45c331da4e49` |

## Verification and limits

- A fresh bare repository fetched only the published tag without a shallow
  boundary or alternate object store. The tag, commit, parent, and tree IDs
  matched, and Git connectivity passed.
- The archive was 1,936 commits ahead of and 441 behind the audited `main`;
  it was 1,936 ahead of and 478 behind the audited vteam branch. Of 533
  advertised branch heads and 512 advertised pull request heads, only the
  preservation branch and PR #703 contained the exact tip. All ancestors
  were also reachable from the open draft [PR #684](https://github.com/jordanhubbard/literate-ai/pull/684),
  which contains the sole parent. [PR #130](https://github.com/jordanhubbard/literate-ai/pull/130)
  merged related agent-entrypoint work; that does not establish equivalent
  changes or coverage of the archived tip.
- GitGuardian passed on the draft. An independent pattern recheck rehashed
  the one exclusive commit, 11 trees, and 10 blobs and scanned their complete
  contents and 20 object path labels. No matches were found in objects
  exclusive to the preservation branch and draft. The archived static-intake
  rejection test was inspected separately: it contains a private-key header
  followed by a newline, with no key body. A pattern scan is not exhaustive
  credential clearance.
- The draft records that the original source and linked-worktree activity
  checks passed. The original checkout was not available for independent
  activity verification. The verification checkout started clean and had no
  linked worktrees. No checkout was relocated or retired, no archived code
  was executed, and implementation tests were not rerun.

## Verify recovery without a checkout

Run this in a new, empty directory. It fetches only the archive tag into a
bare repository, checks the original object identities and connectivity, and
never checks out or runs archived code.

```sh
(
  set -eu
  git init --bare --quiet
  git fetch --no-tags https://github.com/jordanhubbard/literate-ai.git tag archive/pr-703-agent-context-audit
  archive=refs/tags/archive/pr-703-agent-context-audit
  test "$(git for-each-ref --format='%(refname)')" = "$archive"
  test "$(git rev-parse --is-shallow-repository)" = false
  test ! -e objects/info/alternates
  test "$(git cat-file -t "$archive")" = tag
  test "$(git rev-parse "$archive")" = 12ee8b42620aec4609f7aedab994d070d9c53912
  test "$(git rev-parse "$archive^{commit}")" = 720c1a2cdd53e6b6481f1a58669f55da9070968b
  test "$(git show -s --format=%P "$archive^{commit}")" = b749c7160831c7e9285dacda3420b91a05107908
  test "$(git rev-parse "$archive^{tree}")" = 9dfa4c6eadca96549acf631df8c20206efccf570
  git fsck --connectivity-only --no-dangling --no-reflogs "$archive"
  git --no-pager show -s --format='commit %H%nparent %P%ntree %T%n%s' "$archive^{commit}"
)
```
