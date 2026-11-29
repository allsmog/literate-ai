# CI profile selection (unaccepted component draft)

This is a review draft of one retained subsystem. It is not catalog authority.
`scripts/select_ci_profile.py` remains the source of truth. Nothing here transfers
ownership, replaces the script, or authorizes framework publication.

The draft was qualified with the installed console script `litai` from a
non-editable wheel of this checkout (`literate_ai-1.4.0`, module path under
`site-packages`, not the checkout tree). `make install` declined before creating
a host prefix because the Linux host contract still requires Codex and
`LITAI_INSTALL_DEPENDENCIES` was not set. No model egress was authorized.

## Responsibility

Choose the GitHub Actions matrix and the two related gates for one CI event:

- `select_matrix` decides which rows from `.github/ci-matrix.json` run.
- `select_full_qualification` is true only when the event is not an ordinary
  pull request and not a scoped push to `main`.
- `select_freebsd_acl` decides whether the privileged ACL probe runs.

An ordinary pull request is `pull_request` whose base does not start with
`release/`. A scoped push to `main` is a push of `refs/heads/main` whose every
path is documentation, ci-policy, qualification-fixtures, or labs.

## Interfaces

Public functions, also the only symbols the static inventory reported:

| Function | Contract |
| --- | --- |
| `select_matrix(event, base_ref, changed_paths=None)` | Returns `{"include": [...]}` drawn from `.github/ci-matrix.json`. |
| `select_full_qualification(event, base_ref, changed_paths=None)` | Returns a bool. True means the full unscoped matrix. |
| `select_freebsd_acl(event, base_ref, changed_paths=None)` | Returns a bool. True means the ACL probe is in scope. |

`changed_paths is None` fails closed to the broad matrix for an ordinary pull
request (`select_matrix` keeps `pr: true` rows; `select_freebsd_acl` returns
true). A push that is not a scoped `main` push also takes the full matrix.

## Dependencies

- `.github/ci-matrix.json`, read from the repository root next to this script.
  The file is not part of the inventoried source island.
- `git diff` and `git show` for path scope, documentation-manifest comparison,
  and the scoped-feedback check inside `.github/workflows/ci.yml`.
- `CI_BASE_SHA` and `CI_HEAD_SHA` for those git comparisons. Absent values fail
  closed (the documentation-manifest and scoped-feedback shortcuts return false).
- The workflow text that still runs the platform-smoke modules inside the
  Windows test shards and the macOS 3.14 qualification pattern. This component
  only stops selecting the duplicate `platform-smoke` rows on a full matrix.

## Invariants

- Full qualification (not an ordinary pull request, and not a scoped `main`
  push) omits `task == platform-smoke` and still includes the other unscoped
  rows, including `windows-tests` and `conformance`.
- An ordinary pull request of product code still includes `platform-smoke`.
- Scoped documentation, labs, ci-policy, and qualification-fixture pushes do
  not gain the full matrix.
- Elixir-only pull requests may add `elixir-native` rows. Product paths that
  fail `_scope` stay on the ordinary or full matrix, not a narrow scope.
- The selector does not execute the tests it selects.

## Observable behavior

On a push of `src/literate_ai/cli.py` to `refs/heads/main`, `select_matrix`
has no `platform-smoke` row, still has `windows-tests` and `conformance`, and
`select_full_qualification` is true. The same path as a pull request to `main`
still has `platform-smoke`.

That behavior is the body of
`tests/critical/test_ci_action_pins.py`
`test_full_qualification_omits_platform_smoke_already_in_native_shards`
(around line 337). The selector comment at
`scripts/select_ci_profile.py` lines 183–186 states why the full matrix drops
those rows.

## Test evidence

Installed commands, static translator, no `--allow-model-egress`:

| Command | Result |
| --- | --- |
| `litai spec derive scripts/select_ci_profile.py --translator static`, twice | Same inventory. One source entry, `select_ci_profile.py`, digest `sha256:ee51d2a92a0e102f01f7772b3d85fb381cfd7b20f3e25805b8d89ce84a0516e0`, snapshot `sha256:09bcf399b2db5248879dd8a1810a73c9ce6e238ba8bf4dea7d4c04e61e7371dc`. Symbols: `select_freebsd_acl`, `select_full_qualification`, `select_matrix`. `model_egress_authorized` false. `origin_verified` false. |
| `litai spec coverage` on that bundle | 1 covered, 11 implementation-detail. Schema `literate-ai/source-specification-coverage-report@1`. |
| Same derive on `tests/critical/test_ci_action_pins.py` | One source entry. The test module is evidence, not the selector. |
| `litai spec derive scripts/select_ci_profile.py --translator coding-cli --allow-model-egress` | Exit 2. `model_translation.source_intelligence_disabled`. No model call. |
| `litai spec merge scripts/select_ci_profile.py --component ci-profile-selection --project .` | Read-only plan. Not applied. |

The static draft's only normative sentence is that the island contains one
source module. Its review gate is `promotion_eligible: false` because of
blocking uncertainty
`uncertainty:observation:behavior-state:d4eaf068239d3974d560`: static inventory
does not establish the module's runtime behavior. The behavior section above
is a reviewer observation tied to the source and the pin test. It is not an
accepted promotion.

A comment-only copy of the selector, derived outside the repository, kept the
same three symbols and changed both the content digest and the snapshot id.
A harmless edit therefore invalidates the exact inventory identity and leaves
the named interface intact. That copy was not committed.

## Source references

- `scripts/select_ci_profile.py` lines 173–218 (`select_matrix`), 221–225
  (`select_full_qualification`), 228–236 (`select_freebsd_acl`).
- `.github/ci-matrix.json` rows whose `task` is `platform-smoke`.
- `.github/workflows/ci.yml` platform-smoke step and the Windows / macOS shards
  that still run those modules.
- `tests/critical/test_ci_action_pins.py` line 337.

Installed static draft id:
`sha256:1a6d549c1fe44a7c4b8fd8bdb8806d66659fc5479ead1faf6058c4e1a969e7da`.
The generated coordinate was `local/scripts` with title `Scripts`, which is the
parent directory name, not this subsystem's name.

## Unresolved questions

- `litai spec refresh --previous <bundle> scripts/select_ci_profile.py` on the
  installed CLI returns `cli.invalid_json` and tries to read the `.py` path as
  JSON. Incremental refresh of this standalone file is not available through
  that entry point. Repeat derive of the unchanged file did reproduce the same
  inventory.
- `litai spec merge` of this one file plans a component at
  `components/ci-profile-selection/component.md` but the generated body says the
  island contains 54 source modules. The planner inventories the parent
  `scripts/` directory. Applying that plan would claim unrelated scripts and
  was not done.
- File-scoped derive does not inventory `.github/ci-matrix.json` or the
  workflow. Those remain dependencies outside the island. A monorepo boundary
  for this selector is the script plus those two inputs, not `scripts/` as a
  whole.
- Promotion still requires a signed human review. This document does not
  provide that signature, and original source stays authoritative.
