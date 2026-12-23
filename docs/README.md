# Documentation

Start with the map, then use the normative document for the question you have.

## Start here

- [`architecture-overview/index.html`](architecture-overview/index.html) — one-page
  system, SDK and DW package view (open in a browser).
- [`architecture-overview/README.md`](architecture-overview/README.md) — the same
  map in Markdown, including a Mermaid diagram.

## Reference

| Document | Use it for |
|---|---|
| [`SRS.md`](SRS.md) | Functional/non-functional requirements, interfaces, acceptance gates |
| [`TECHNICAL_ARCHITECTURE.md`](TECHNICAL_ARCHITECTURE.md) | Responsibility boundaries, execution contracts, suspension/resume |
| [`API_STABILITY.md`](API_STABILITY.md) | Stable/beta/internal API and `1.x` change rules |
| [`api/reference.md`](api/reference.md) | Generated public Python API |
| [`api/openapi.json`](api/openapi.json) | HTTP OpenAPI snapshot |
| [`TECH_DEBT.md`](TECH_DEBT.md) | Current debt status, open items and accepted limitations |

## Guides

- [`guides/dw-starter.md`](guides/dw-starter.md) — build a DW package.
- [`guides/unit-testing-nodes.md`](guides/unit-testing-nodes.md) — test one Node in
  isolation with `NodeTestHarness`.
- [`guides/agentic-tools.md`](guides/agentic-tools.md) — ToolSpec, LLM tool calling,
  agent loop, MCP `tools/list` and multi-server routing.
- [`guides/skills-and-agents-md.md`](guides/skills-and-agents-md.md) — package-local
  skills, `SKILL.md` loading, AGENTS.md hierarchy and NodeContext integration.
- [`guides/process-memory.md`](guides/process-memory.md) — process-scoped AI
  memory for Flowable multi-Node flows.
- [`guides/run-guide.md`](guides/run-guide.md) — Docker/local commands and scenarios.
- [`guides/all-in-one-testing-guide.md`](guides/all-in-one-testing-guide.md) — full
  acceptance matrix.
- [`guides/debugging-guide.md`](guides/debugging-guide.md) — trace, debugger and
  failure workflows.

## Operations and releases

- [`operations/runbook.md`](operations/runbook.md) — topology, health, stuck
  executions and incident steps.
- [`RELEASE.md`](RELEASE.md) — reusable release gate and checklist.
- [`RELEASE_1.0_PLAN.md`](RELEASE_1.0_PLAN.md) — rationale and outcome of the
  1.0 developer release.

## Decisions

- [`adr/0001-mvp-decisions.md`](adr/0001-mvp-decisions.md) — runtime, Flowable,
  persistence and deployment decisions.

The historical implementation plan is no longer shipped in `docs/`; it remains
in git history for release archaeology.

## License

This project is released under the [MIT License](../LICENSE).
