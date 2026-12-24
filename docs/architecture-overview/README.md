# Architecture overview

A one-page, diagram-first map of the project. Read this before diving into the
normative documents.

**Open the visual overview:** [`index.html`](index.html) — self-contained, no
server or network required.

## Three views

| View | Question it answers | Detailed source |
|---|---|---|
| System | How do Flowable, the service, Postgres, LangGraph and platform services fit together? | [`../TECHNICAL_ARCHITECTURE.md`](../TECHNICAL_ARCHITECTURE.md) |
| SDK | What does `dw-sdk` own, and what does it deliberately not own? | [`../API_STABILITY.md`](../API_STABILITY.md), [`../api/reference.md`](../api/reference.md) |
| DW package | How should a team structure the Digital Worker they ship? | [`../guides/dw-starter.md`](../guides/dw-starter.md) |

## Static view

```mermaid
flowchart LR
    subgraph Business["Business orchestration"]
        BPMN["Flowable BPMN"]
    end

    subgraph Runtime["AI Node Service (one DW package, N replicas)"]
        API["HTTP API\n/ v1"]
        Worker["Flowable worker"]
        Engine["Graph dispatch\n+ attempt ledger"]
    end

    subgraph Data["Durable state"]
        Ledger[("dw_* ledger\nPostgres")]
        Checkpoints[("LangGraph\ncheckpoints")]
        Memory[("Process memory\ndw_memory_entries")]
        Artifacts[("Artifact storage")]
    end

    subgraph Platform["Platform services"]
        LLM["LLM gateway"]
        MCP["MCP tools"]
        Events["Event ingress"]
    end

    BPMN --> Worker --> Engine
    API --> Engine
    Engine --> Ledger
    Engine --> Checkpoints
    Engine --> Memory
    Engine --> LLM
    Engine --> MCP
    Engine --> Artifacts
    Events --> API
    Ledger -. reconciliation .- Checkpoints
```

## Invariants

- **Flowable owns business process state.** The SDK never becomes a BPMN engine.
- **LangGraph owns Graph state and checkpoints.** The SDK never becomes a Graph
  engine or checkpoint store.
- **The SDK owns contracts and execution coordination.** Nodes, resources,
  errors, attempt fencing, correlation and the durable ledger live here.
- **One DW package per deployment.** No multi-tenant runtime or cross-DW
  resource sharing.
- **Delivery is at-least-once, never exactly-once.** Every side effect needs a
  stable idempotency key; the ledger plus reconciliation closes the gap.
- **Knowledge is layered.** Platform services provide LLM, MCP, event ingress and
  artifacts; the DW package owns business prompts, resources, skills, `AGENTS.md`
  and Graph logic.
- **Skills/instructions are package-local.** `SKILL.md` files and hierarchical
  `AGENTS.md` feed `NodeContext`; they do not grant tool permissions.
- **Process memory is curated context, not Graph state.** `NodeContext.memory` is
  scoped by package and Flowable process/execution, stored separately from
  LangGraph checkpoints and the execution ledger.

## Maintaining this view

Update the overview when a responsibility boundary moves, not when an internal
helper changes. The detailed documents remain normative; this folder is the
short map.
