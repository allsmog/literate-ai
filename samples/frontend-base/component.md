---
namespace: samples
version: 1.0.0
display_name: Front-end base
profiles:
  - application
  - frontend
  - sample
sample: true
inheritable: false
provides:
  - name: application.web-frontend
    version: 1.0.0
    interface: null
requires: []
authoring_inputs:
  - kind: specification-to-source-skill
    uri: skills/specification-to-source/frontend-application/SKILL.md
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
    capability_contract: application.web-frontend
  - slot_id: ui
    axis: implementation.ui-framework
    cardinality: zero-or-one
    capability_contract: application.web-frontend
  - slot_id: packages
    axis: packaging
    cardinality: zero-or-one
    capability_contract: application.web-frontend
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
  - name: page
    kind: web-application
    path: page
acceptance_contracts: []
source_dependencies: []
---
# Front-end base

The page renders the supplied landmark ids in order. The default target pins
JavaScript and leaves React unselected. `ui-react` remains an optional Flavor. The
language slot requires `application.web-frontend`.

```mermaid
flowchart LR
    P["Page specification"] --> U["Front-end parent"]
    U -.-> R["React delta via ui-react"]
```

## Application contract

| Concern | Decision |
| --- | --- |
| Kind | `web-application` |
| Language | JavaScript |
| UI | Optional React via `ui-react` |
| Packages | Optional lockfile-pinned npm via `package-npm` |

### Requirement: Render landmarks without React

`page` accepts one object with `landmarks`, an array of strings. The result has exactly
`rendered`, those ids in order, and `react_selected` false when `ui-react` is absent.

#### Scenario: Landmarks render on the JavaScript page

- **WHEN** landmark ids are supplied and React is not selected
- **THEN** `rendered` equals those ids in order and `react_selected` is false
