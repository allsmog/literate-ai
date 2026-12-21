# PR #731: Managed-workspace recovery archive

[Draft PR #731](https://github.com/jordanhubbard/literate-ai/pull/731) preserves
170 tool-managed madmax workspaces before the planned rehome.
`archive/pr-731-madmax-managed-workspaces` pins the exact archive commit
independently of the draft and preservation branch. This is a recovery archive,
not an implementation change to merge, squash, or rebase. The archive commit
changes only `docs/history/managed-workspaces/madmax-20261214/`; none of the
recovered histories is its parent.

| Identity | Digest |
| --- | --- |
| [Archive commit](https://github.com/jordanhubbard/literate-ai/commit/fda3d055d2b1b39858f82ce8af9972ffdadcdec1) | `fda3d055d2b1b39858f82ce8af9972ffdadcdec1` |
| Sole parent (audited default-branch revision) | `9e93193236fea0747117a1ba14853e9d70e3cdac` |
| Complete archive commit tree | `0e360e2379c6e13377597bdf6b42c007d2959d5c` |
| `recovered.bundle` SHA-256 | `3b8a86bac392fcb61be4b658e1bfc84b15a191b2cf201c5058253ef8f7f52c90` |
| `manifest.json.gz` SHA-256 | `2ffa05afe14c52173ae696a0a02acf7598988f8a10e06bb6889c6bf5a6c74ed9` |

## Verification and limits

- The source-side audit reported full Git-control/workspace activity checks,
  exact HEAD, raw index, and file capture, and complete commit/tree comparisons.
  The original workspaces and private evidence were unavailable for this recheck.
  Raw source indexes and tool-path mappings remain private. A reconstructed index
  restores the tree, not stat cache entries or special index flags.
- In a fresh non-shallow store with no alternates, 176 exact commit tips fetched
  from GitHub supplied all 115 bundle prerequisites and the public commit/tree
  matches. The bundle restored all 156 recovery refs and `git fsck --full`
  passed. All 170 manifest HEADs resolve and all 340 index and working-state
  bindings match their complete Git tree IDs. The bundle provides one original
  non-public HEAD, four index bindings, and 152 working-state bindings; one
  working-state binding reuses its recovered index commit. The other bindings
  use the exact public commits listed in the manifest. These counts are bindings,
  not counts of unique content or a claim of obsolescence.
- 151 recorded working trees are empty. Two contexts each record an extra
  porcelain deletion whose path is absent from both the HEAD and staged trees.
  The path is preserved in the status metadata, not fabricated as a tree entry.
  A disposable checkout rehearsal reproduced separate staged and unstaged
  changes using the saved HEAD and index tree.
- Rehashing and scanning all 25,184 objects carried by the bundle, including
  all 10,924 exported blobs, covered 790,971,734 blob bytes. The 24 matches
  to Literate AI's credential patterns were dummy test fixtures: URLs on the
  reserved `example.test` domain or tokens used by configuration tests. The
  decompressed manifest had no matches. This is a pattern scan, not proof that
  no sensitive material exists.
- The draft's documentation check fails because its 24,869,474-byte bundle
  exceeds the 16 MiB per-file documentation limit. Keep the tagged bytes off
  the implementation branch rather than weaken that gate or rewrite the draft.
  No source workspace was moved by this audit, no recovered implementation was
  executed, and implementation tests were not rerun.

## Verify recovery without changing your checkout

Fetch the tagged archive into one scratch store, then use only GitHub history
as the prerequisite source for a second store. This fetches Git history and
imports the bundle without checking out or running any archived code.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE
  tmp=$(mktemp -d)
  url=https://github.com/jordanhubbard/literate-ai.git
  tag=archive/pr-731-madmax-managed-workspaces
  path=docs/history/managed-workspaces/madmax-20261214
  git init --bare --quiet "$tmp/archive.git"
  git -C "$tmp/archive.git" fetch --depth=1 --no-tags "$url" tag "$tag"
  tip=$(git -C "$tmp/archive.git" rev-parse "refs/tags/$tag^{commit}")
  test "$tip" = fda3d055d2b1b39858f82ce8af9972ffdadcdec1
  test "$(git -C "$tmp/archive.git" cat-file commit "$tip" | grep '^parent ' | cut -d ' ' -f 2)" = \
    9e93193236fea0747117a1ba14853e9d70e3cdac
  test "$(git -C "$tmp/archive.git" rev-parse "$tip^{tree}")" = 0e360e2379c6e13377597bdf6b42c007d2959d5c
  git -C "$tmp/archive.git" show "$tip:$path/recovered.bundle" > "$tmp/recovered.bundle"
  git -C "$tmp/archive.git" show "$tip:$path/manifest.json.gz" > "$tmp/manifest.json.gz"
  printf '%s  %s\n' 3b8a86bac392fcb61be4b658e1bfc84b15a191b2cf201c5058253ef8f7f52c90 \
    "$tmp/recovered.bundle" | sha256sum -c -
  printf '%s  %s\n' 2ffa05afe14c52173ae696a0a02acf7598988f8a10e06bb6889c6bf5a6c74ed9 \
    "$tmp/manifest.json.gz" | sha256sum -c -
  python3 -I - "$tmp" > "$tmp/public-wants" <<'PY'
import gzip
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
wants = set()
with (root / 'recovered.bundle').open('rb') as bundle:
    for line in bundle:
        if line == b'\n':
            break
        if line.startswith(b'-'):
            wants.add(line[1:].split()[0].decode('ascii'))
with gzip.open(root / 'manifest.json.gz') as stream:
    manifest = json.load(stream)
for entry in manifest['contexts']:
    if entry['head_publicly_retained']:
        wants.add(entry['head'])
    for key in ('index_public_commit', 'working_public_commit'):
        if entry[key] is not None:
            wants.add(entry[key])
for oid in sorted(wants):
    if not re.fullmatch('[0-9a-f]{40}', oid):
        raise SystemExit('invalid prerequisite identity')
    print(f'{oid}:refs/audit/public/{oid}')
PY
  git init --bare --quiet "$tmp/restore.git"
  git -C "$tmp/restore.git" fetch --quiet --no-tags --stdin "$url" < "$tmp/public-wants"
  test "$(git -C "$tmp/restore.git" rev-parse --is-shallow-repository)" = false
  test ! -e "$tmp/restore.git/objects/info/alternates"
  git -C "$tmp/restore.git" bundle verify "$tmp/recovered.bundle"
  git -C "$tmp/restore.git" fetch --quiet "$tmp/recovered.bundle" 'refs/recovery/*:refs/recovery/*'
  test "$(git -C "$tmp/restore.git" for-each-ref --format='%(refname)' refs/recovery | wc -l)" -eq 156
  git -C "$tmp/restore.git" fsck --full --no-dangling --no-reflogs
  printf 'Verified recovery store: %s/restore.git\n' "$tmp"
)
```

For a single workspace, select its anonymous record in the decompressed
manifest. In a **disposable checkout** with access to the restored objects,
switch to its `working_recovery_commit` (or `working_public_commit` if there
is no recovery commit). Then `git reset --soft <head>` and
`git read-tree <index_tree>`. Verify that `git write-tree` reports the saved
`index_tree` before inspecting staged and unstaged changes independently.
