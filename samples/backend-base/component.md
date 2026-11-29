---
namespace: samples
version: 1.0.0
display_name: Back-end base
profiles:
  - application
  - service
  - sample
sample: true
inheritable: false
provides:
  - name: sample.portable-app
    version: 1.0.0
    interface: null
requires: []
authoring_inputs:
  - kind: specification-to-source-skill
    uri: skills/specification-to-source/mcp-application/SKILL.md
  - kind: specification-to-source-skill
    uri: skills/specification-to-source/backend-application/SKILL.md
  - kind: specification-to-source-skill
    uri: skills/specification-to-source/backend-application/python-service-application/SKILL.md
  - kind: specification-to-source-skill
    uri: skills/specification-to-source/backend-application/rust-service-application/SKILL.md
  - kind: specification-to-source-skill
    uri: skills/specification-to-source/portable-specification-planning/SKILL.md
workflow_definition:
  uri: workflows/sample-host.md
routing_policy:
  uri: routing/sample-host.json
flavor_slots:
  - slot_id: language
    axis: implementation.language-ecosystem
    cardinality: exactly-one
    capability_contract: sample.portable-app
  - slot_id: os
    axis: platform.os
    cardinality: exactly-one
    capability_contract: sample.portable-app
  - slot_id: build-system
    axis: build.system
    cardinality: zero-or-one
    capability_contract: sample.portable-app
  - slot_id: toolchain
    axis: toolchain
    cardinality: zero-or-one
    capability_contract: sample.portable-app
entrypoints:
  - name: service
    kind: persistent-service
    path: service
acceptance_contracts: []
source_dependencies: []
---
# Back-end base

The request path answers from the supplied local resource ids. A known id returns
status 200. An unknown id returns status 404. Both results record zero upstream calls.
The Python service chapter is the default language; the Rust chapter stays pinned for
an explicit `+lang-rust` selection.

```mermaid
flowchart LR
    S["HTTP API"] --> D[("Local store")]
    M["Embedded MCP"] --> D
```

## Application contract

| Concern | Decision |
| --- | --- |
| Kind | `persistent-service` |
| Store | Local; request paths do not call the expensive upstream |

### Requirement: Local store answers requests

`service` accepts one object with `known`, an array of resource ids, and `requested`,
one id. The result has exactly `status` and `upstream_calls`. `status` is 200 when
`requested` is in `known` and 404 otherwise. `upstream_calls` is 0.

#### Scenario: Missing resource is a structured error

- **WHEN** `requested` is absent from `known`
- **THEN** the result status is 404 and `upstream_calls` is 0
