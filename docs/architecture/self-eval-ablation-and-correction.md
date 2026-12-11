# Blinded skill ablation and recurring-mistake structural correction

This document records the architecture and retained empirical evidence for
`SELF-EVAL-001`, which replaces retired static skill scoring with behavioral
ablation testing (`litai skills ablate`) and closes the loop on repeated
engineering defects through executable structural enforcers
(`skills/agent/correct-recurring-mistakes/SKILL.md`, `litai skills mine-mistakes`,
and `litai skills check-enforcers`).

## Blinded skill ablation harness

Implemented in `src/literate_ai/skill_ablation_evaluation.py` and exposed via
`litai skills ablate`:

- **Sanitized working directories:** Every `(task, arm, replicate)` run executes
  in an anonymized temporary workspace (`ws-<sha256-prefix>`) with arm labels
  stripped from directory and file names. Path traversal and arm-name leaks fail
  closed.
- **Observer-effect meta-token guard:** Prompts, skill files, and judge inputs
  are scanned before execution and refused fail-closed if observer-effect
  meta-tokens (`ablation`, `blinded eval`, `control arm`, `treatment arm`,
  `you are being evaluated`, `/no-prose`, and similar cues) appear.
- **Transcript file-open audit:** Provider-neutral transcript events record
  which workspace skill files were actually opened versus merely present on disk,
  flagging unopened bloat and unexpected external reads.
- **Deterministic probe grading first:** Executable/structured probes always run
  before any subjective judge and retain primary authority.
- **Optional order-swapped cross-vendor judge:** Pairwise comparisons enforce
  strict vendor separation (`judge_vendor != subject_vendor`), execute in both
  orders `(A, B)` and `(B, A)`, detect position bias (`tie_position_bias`), and
  never override deterministic probe failures.
- **Pre-registered prune rules:** `PrunePolicy` thresholds are hashed into
  `prune_policy_identity` prior to execution and emit deterministic verdicts
  (`keep`, `prune`, `convert_to_executable_check`, or `inconclusive`).

### Retained 3-arm prose ablation scorecard

Reproducible command (baseline `origin/main` `013a47acb4`):

```bash
litai skills ablate --project . --replicates 3 \
  --baseline-ref 013a47acb46d2166b3ca1713ec033187a29e50f5 \
  --output verification/self-eval-blinded-ablation-scorecard.json
```

Retained artifact: `verification/self-eval-blinded-ablation-scorecard.json`.

| Arm | Tasks | Median probe pass rate | Max replicate spread | Median skill open rate | Total skill bytes |
| --- | --- | --- | --- | --- | --- |
| `full` | 3 (2 native, 1 generation) | `1.0000` | `0.0000` | `1.0000` | `74,217` |
| `domain_only` | 3 (2 native, 1 generation) | `1.0000` | `0.0000` | `1.0000` | `66,964` |
| `minimal_root` | 3 (2 native, 1 generation) | `0.2500` | `0.0000` | `1.0000` | `1,953` |

Before/after prose pruning over audited high-traffic skills (`54,581 B` ->
`54,028 B`, `-553 B` net reduction with zero behavioral loss):

| Audited skill | Before bytes | After bytes | Delta | Disposition |
| --- | --- | --- | --- | --- |
| `SKILL.md` | `9,173` | `8,795` | `-378` | Pruned Windows path-limit and optional-diagnostic prose duplicating `litai project validate` and `docs/development/release-gates.md` |
| `skills/agent/record-user-directed-work/SKILL.md` | `11,144` | `10,969` | `-175` | Pruned lifecycle-header enum prose duplicating `litai project validate` and routed recurring defects to `skills/agent/correct-recurring-mistakes/SKILL.md` |

## Recurring-mistake structural correction loop

Implemented in `src/literate_ai/recurring_mistake_correction.py`, wrapped by
`skills/agent/correct-recurring-mistakes/SKILL.md`, and exposed via
`litai skills mine-mistakes` and `litai skills check-enforcers`:

```mermaid
flowchart LR
    H[Git history fix/revert commits] --> C[Cluster >=2 occurrences]
    C --> L[Pick highest level: architecture -> types_lint_ci -> behavior_test -> prose_last]
    L --> P[Prove check fails on historical pre-fix commit and passes on HEAD]
    P --> T[Record in rule-to-enforcer table]
```

### Rule-to-enforcer table

Retained proof artifact: `verification/recurring-mistake-enforcers.json`
(`all_proven: true` via `litai skills check-enforcers --project . --prove-history`).

| Mistake class | Enforcer level | Executable enforcer | Historical fix commits | Pre-fix proof commits |
| --- | --- | --- | --- | --- |
| `schema-public-id-unregistered` | `types_lint_ci` | `literate_ai.recurring_mistake_correction:check_schema_public_id_index` | `64b2dfa00`, `5eee157f0` | `64b2dfa00~1` (1 finding), `5eee157f0~1` (2 findings) |
| `agent-skill-template-drift` | `types_lint_ci` | `literate_ai.recurring_mistake_correction:check_agent_skill_template_parity` | `fc98330bd`, `868d2272b` | `fc98330bd~1` (4 findings), `868d2272b~1` (1 finding) |
| `roadmap-goal-heading-and-anchor-drift` | `types_lint_ci` | `literate_ai.recurring_mistake_correction:check_roadmap_goal_heading_and_anchors` | `64f648c49`, `a003e46c6` | `64f648c49~1` (1 finding), `a003e46c6~1` (1 finding) |
| `runtime-source-test-import-leak` | `types_lint_ci` | `literate_ai.recurring_mistake_correction:check_runtime_source_test_imports` | `9f2d948e9` | `9f2d948e9~1` (1 finding) |
