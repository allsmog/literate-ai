# PR #724: Recovered release working-state archive

[PR #724](https://github.com/jordanhubbard/literate-ai/pull/724) preserves 12
uncommitted file versions from a recovered release worktree: qualification
helpers and tests, presentation sources, the generated slide deck, and review
evidence. `archive/pr-724-release-working-state` pins the recovery commit
independently of the draft PR and its branch. The draft is for recovery, not a
proposal to land the historical implementation. Do not rebase, squash, or merge
it to preserve it.

| Identity | Git object |
| --- | --- |
| [Archive commit](https://github.com/jordanhubbard/literate-ai/commit/729f815e1e697a19f52110fafc5754cd3e6a5634) | `729f815e1e697a19f52110fafc5754cd3e6a5634` |
| Original base (sole parent) | `d19d5ce1bfba26444e089602a1e66a30739399a8` |
| Complete archived tree | `5b10a0a011416fa08817069281ab1dae9ba6c951` |

## Verification and limits

- The original migration audit recorded a full working-tree comparison, exact
  source hashes, executable modes, and a staged/working-state audit. It found
  eight other dirty worktrees that exactly matched separately preserved recovery
  commits. This follow-up did not have the original worktrees or source-only
  refs; it verifies the published snapshot, not the source index or the eight
  matches independently.
- The complete local tree agrees with GitHub's untruncated tree listing: 7,053
  entries, including six executable files. Reapplying the 12 archived entries to
  the original base in a temporary index reproduced the exact tree. Relative to
  that base there are ten modifications and two additions, with no deletions or
  mode changes. `publish_google_workspace.py` is the sole executable among the
  changed paths. GitHub's PR file list includes older branch history; use the
  archive's sole-parent diff to isolate the 12 versions.
- Across 7,362 reachable commits from 531 other published branches (including
  `main` at `a59e7863`) and 415 other open or merged PR heads, no history
  contained the archive commit or had its exact complete tree. That does not
  mean every individual file version is unique.
- The follow-up rehashed all 12 raw Git blobs and scanned them, their paths, and
  the archive commit message for credential patterns. The slide deck passed ZIP
  integrity checks. Its 154 members were scanned after decompression, including
  text and attributes parsed from 141 Office XML and relationship files. The
  scan returned no matches and GitGuardian passed on the draft; neither proves
  the absence of secrets. No archived code was executed or implementation tests
  rerun, and this receipt does not qualify a release.

## Inspect without changing your checkout

```sh
(
  set -e
  git fetch origin tag archive/pr-724-release-working-state
  archive=refs/tags/archive/pr-724-release-working-state
  base=d19d5ce1bfba26444e089602a1e66a30739399a8
  test "$(git rev-parse "$archive^{commit}")" = 729f815e1e697a19f52110fafc5754cd3e6a5634
  test "$(git rev-parse "$archive^1")" = "$base"
  test "$(git rev-parse "$archive^{tree}")" = 5b10a0a011416fa08817069281ab1dae9ba6c951
  git diff-tree --no-commit-id --raw --no-renames -r "$base" "$archive^{commit}"
)
```

Recompute a checksum below with `git cat-file blob "$archive:$path" | sha256sum`
(using the same `archive` ref and a repository-relative `path`). These are
SHA-256 hashes of stored bytes, before any checkout filters.

```text
2fb4bf064d7b22496986692a68d819adb23b8139abf004674c64b4e43484e80c  docs/presentations/literate-ai-manager-overview/build_deck.py
918d0a2c09a321e4ff1e3b3ba7d078ec050363ea7c8bfe747a3ffff149c7260a  docs/presentations/literate-ai-manager-overview/literate-ai-manager-and-engineering-overview.pptx
13541126db39914f9bce46444abe0e22fedb566ac7b40da08760f21c9b47e2d4  docs/presentations/literate-ai-manager-overview/publish_google_workspace.py
b9a15c2b07c144ec719d09eca870a04ab3afb4f521d3e566946f8d7294a03c72  src/literate_ai/_filesystem.py
b5c34f3483580292c202485cf71d5d0f4c90c169f7d00cfe145fd6fa6abe5245  src/literate_ai/adapters/evidence_files.py
06f5bcf5c6491422a7ba2e9ebbc9261b356537b82bfaf797b67fdf19870094fe  src/literate_ai/adapters/evidence_staging.py
1734647d65d2b6b8d92ca85d93e6c07ab8a98e45005e1bc726371ef57d635dca  src/literate_ai/adapters/harness_inventory.py
be5bd080484247fd712de60fa61b6f40d5e1536013effc2a7392902e06fbf6e4  tests/critical/test_google_workspace_publication.py
2147680f936d5c2bcc0a3429a01843af5be757fdaf642d8749fe24da57facf61  tests/critical/test_installed_monorepo_guard_result.py
612911978e4e0b529c549138edfc21017aceb62cfa06591d5ee8e2e7c0d8beef  tests/e2e/test_harness_inventory.py
bee3f4c0b4d532895cbd05c8bdbb0319164974800dd223d4da7e555e2de10621  verification/manager-overview-recorded-spans.json
56fffea8d32c7bef9bc5d23315ca9e49ffb99ad543ff55e5666e2c2a3edb27b8  verification/release-collateral-1.4-review.json
```
