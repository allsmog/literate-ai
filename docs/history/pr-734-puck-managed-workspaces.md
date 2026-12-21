# PR #734: Puck managed-workspace recovery archive

[Draft PR #734](https://github.com/jordanhubbard/literate-ai/pull/734) preserves
one tool-managed workspace before rehoming. The tag
`archive/pr-734-puck-managed-workspaces` pins the exact archive independently
of the draft and preservation branch. The archive adds only
`docs/history/managed-workspaces/puck-20261214--parent-today/`. Restored refs
do not become archive commit parents or add implementation ancestry to the
integration branch. Keep the 30,837,471-byte bundle on the archive ref: it
exceeds the project's 16 MiB per-file documentation limit. Do not rebase,
squash, or merge the draft as an implementation change.

| Identity | Digest |
| --- | --- |
| [Archive commit](https://github.com/jordanhubbard/literate-ai/commit/53cdfa3f90643c67c2016a26a72962259dbac347) | `53cdfa3f90643c67c2016a26a72962259dbac347` |
| Sole parent (audited default-branch revision) | `9e93193236fea0747117a1ba14853e9d70e3cdac` |
| Complete archive commit tree | `113498f0b7a381b1c48263ea8f2de7d4b459fde6` |
| `recovered.bundle` SHA-256 | `70b2cc5aa77362b826221a8163c6e00da160e56b38e4b7d9bd78fe50ab22e2b1` |
| `manifest.json` SHA-256 | `02fca687a33c51b639517e4ed9aef7aa3e259437818985d71cabf1f030b298be` |

## Verification and limits

- The source-side audit reports an inactivity check, exact Git and index
  capture, and full file/tree comparisons. This recheck did not have the source
  workspace or private migration evidence. The original raw index and tool-path
  map remain private; a tree-derived index does not restore stat cache entries
  or special index flags. No workspace was rehomed by this recheck.
- In a new, non-shallow Git store without alternates, fetching 379 exact tips
  from GitHub supplied all 15 prerequisites and all public bindings. The
  manifest accounts for 486 original ref bindings: 418 exact public bindings
  and 68 bundle refs pointing to 67 distinct objects. Every binding matched,
  and `git fsck --full` passed. No recorded ref was discarded as obsolete.
- The manifest records an empty status, and the saved original HEAD
  `794bae9828a801624e32644d0510a90295878ec5` matches both the staged and complete
  working tree `ac00140813a0b2bf6eadc621b8154af8bfb31cf0`. The public commit
  supplies all three identities; the bundle carries the original local-only
  ref targets. Rebuilding the index gave the exact saved tree. A disposable
  conversion-free checkout had empty porcelain status and matched all 6,248
  files by stored bytes and Git modes. There are no staged or unstaged changes
  to replay in this context.
- Rehashing and credential-pattern scanning covered all 15,913 exported blobs
  (2,024,379,028 bytes) and the manifest. All 35 matches were in unit-test
  fixtures with reserved or loopback hosts or synthetic token values. The
  manifest had no matches. A pattern scan does not prove the absence of secrets.
- No recovered implementation was executed and implementation tests were not
  rerun.

## Verify and restore without touching your checkout

Run this in a POSIX shell with Git, Python 3, and `sha256sum`. The archive and
restore stores are separate; only GitHub supplies prerequisite objects. The
script prints the disposable bare restore store when it succeeds.

```sh
(
  set -eu
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE GIT_INDEX_FILE
  export GIT_NO_REPLACE_OBJECTS=1
  tmp=$(mktemp -d)
  url=https://github.com/jordanhubbard/literate-ai.git
  tag=archive/pr-734-puck-managed-workspaces
  path=docs/history/managed-workspaces/puck-20261214--parent-today
  archive="$tmp/archive.git"
  restore="$tmp/restore.git"
  git init --bare --quiet "$archive"
  git -C "$archive" fetch --quiet --depth=1 --no-tags "$url" tag "$tag"
  tip=$(git -C "$archive" rev-parse "refs/tags/$tag^{commit}")
  test "$tip" = 53cdfa3f90643c67c2016a26a72962259dbac347
  test "$(git -C "$archive" cat-file commit "$tip" | grep '^parent ')" = \
    'parent 9e93193236fea0747117a1ba14853e9d70e3cdac'
  test "$(git -C "$archive" rev-parse "$tip^{tree}")" = 113498f0b7a381b1c48263ea8f2de7d4b459fde6
  git -C "$archive" show "$tip:$path/recovered.bundle" > "$tmp/recovered.bundle"
  git -C "$archive" show "$tip:$path/manifest.json" > "$tmp/manifest.json"
  printf '%s  %s\n' \
    70b2cc5aa77362b826221a8163c6e00da160e56b38e4b7d9bd78fe50ab22e2b1 "$tmp/recovered.bundle" \
    02fca687a33c51b639517e4ed9aef7aa3e259437818985d71cabf1f030b298be "$tmp/manifest.json" | sha256sum -c -
  python3 -I - "$tmp" > "$tmp/wants" <<'PY'
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
with (root / 'recovered.bundle').open('rb') as bundle:
    wants = {line[1:].split()[0].decode('ascii')
             for line in iter(bundle.readline, b'\n') if line.startswith(b'-')}
manifest = json.loads((root / 'manifest.json').read_bytes())
context, = manifest['contexts']
wants.update(ref['oid'] for ref in context['local_refs'] if ref['publicly_retained'])
for key in ('head', 'index_public_commit', 'working_public_commit'):
    wants.add(context[key])
for oid in sorted(wants):
    if not re.fullmatch('[0-9a-f]{40}', oid):
        raise SystemExit('invalid public object identity')
    print(f'{oid}:refs/audit/public/{oid}')
PY
  git init --bare --quiet "$restore"
  git -C "$restore" fetch --quiet --no-tags --stdin "$url" < "$tmp/wants"
  test "$(git -C "$restore" rev-parse --is-shallow-repository)" = false
  test ! -e "$restore/objects/info/alternates"
  git -C "$restore" bundle verify "$tmp/recovered.bundle"
  git -C "$restore" fetch --quiet "$tmp/recovered.bundle" 'refs/recovery/*:refs/recovery/*'
  test "$(git -C "$restore" for-each-ref --format='%(refname)' refs/recovery | wc -l)" -eq 68
  git -C "$restore" fsck --full --no-dangling --no-reflogs
  head=794bae9828a801624e32644d0510a90295878ec5
  tree=ac00140813a0b2bf6eadc621b8154af8bfb31cf0
  test "$(git -C "$restore" rev-parse "$head^{tree}")" = "$tree"
  export GIT_INDEX_FILE="$tmp/restored.index"
  git -C "$restore" read-tree "$tree"
  test "$(git -C "$restore" write-tree)" = "$tree"
  printf 'Verified recovery store: %s\n' "$restore"
)
```

Inspect the recovered bindings with `git -C <restore.git> for-each-ref
refs/recovery`. To materialize the saved clean state, set `restore` to the
printed store path and use a new checkout on a POSIX filesystem. Disable
checkout conversions to get the exact stored bytes: the repository's normal
attributes convert two files to CRLF even though Git still reports a clean
status. The original HEAD, not an arbitrary bundle ref, is the saved working
state.

```sh
(
  set -eu
  : "${restore:?Set restore to the verified bare store path}"
  unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_OBJECT_DIRECTORY GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE GIT_INDEX_FILE
  export GIT_NO_REPLACE_OBJECTS=1
  checkout=$(mktemp -d)
  git init --quiet --template= "$checkout"
  mkdir -p "$checkout/.git/info"
  printf '%s\n' '* -text !eol -filter -ident -working-tree-encoding' > "$checkout/.git/info/attributes"
  git -C "$checkout" config core.autocrlf false
  git -C "$checkout" fetch "$restore" refs/audit/public/794bae9828a801624e32644d0510a90295878ec5
  git -C "$checkout" switch --detach FETCH_HEAD
  printf 'Recovered checkout: %s\n' "$checkout"
)
```
