# Changelog

All notable changes to this repository are documented here.

## [2.0.1] — 2026-12-25

### Added

- GitHub Actions PyPI publishing workflows using Trusted Publishing:
  `.github/workflows/publish-pypi.yml` for `ai-dw-sdk` and
  `.github/workflows/publish-create-dw-pypi.yml` for `create-dw`.

### Changed

- Renamed the SDK PyPI distribution from `dw-sdk` (already taken) to
  `ai-dw-sdk`; Python imports remain `dw_sdk` and `ai_node_service`.
- `create-dw` 2.0.1 generates projects depending on `ai-dw-sdk>=2.0,<3.0` and
  renames vendored license artifacts to `ai-dw-sdk-LICENSE`.

### Upgrade notes

- Existing `create-dw` 2.0.0 projects should change the `dw-sdk` dependency in
  `pyproject.toml` to `ai-dw-sdk`, or regenerate with `create-dw` 2.0.1.

## [2.0.0] — 2026-12-24

### Added

- Diagram-first architecture overview at `docs/architecture-overview/` covering
  the system, SDK and recommended DW package structure.
- MIT copyright/SPDX headers in project-authored source files.
- `create-dw --sdk-mode vendored` for self-contained projects that embed
  `dw_sdk` and `ai_node_service` instead of depending on `dw-sdk`; `package`
  remains the default.
- `dw_sdk.testing.NodeTestHarness` for isolated, network-free Node unit tests,
  plus the `docs/guides/unit-testing-nodes.md` guide.
- Package-local `ToolSpec`/`ToolCatalog` contracts and OpenAI-compatible LLM tool
  calling in `LLMService.generate()`.
- `run_agent_loop()` bounded agentic tool loop with per-step idempotency,
  safe tool-error mode and transcript records.
- MCP Streamable HTTP `tools/list` discovery and multi-server `MCPToolRouter`
  configured through `mcp.servers`.
- Agentic tools guide at `docs/guides/agentic-tools.md`.
- Package-local skills: `SkillSpec`, `SkillCatalog`, `load_skills()` with
  `SKILL.md` YAML frontmatter, file inventory and checksums.
- Hierarchical `AGENTS.md` loading through `AgentsDocument`,
  `AgentsInstructions` and `load_agents_md()`.
- `DWPackage.skills` / `DWPackage.agents_md` exposed on `NodeContext` with
  `context.agent_instructions()`, plus sample DW skill/AGENTS.md and guide at
  `docs/guides/skills-and-agents-md.md`.
- Process-scoped AI memory: `MemoryScope`, `MemoryEntry`, `MemoryContext`,
  `MemoryStore`, `InMemoryMemoryStore`, `MemoryService` and
  `NodeContext.memory`, with Flowable process-instance scope resolution.
- `PostgresMemoryStore` plus additive `dw_memory_entries` migration, retention
  pruning in the recovery worker, and `memory.*` settings (disabled by default).
- `process-memory` sample Graph, memory guide at
  `docs/guides/process-memory.md`, unit/Postgres conformance tests.
- `ai-node-service resources check|sync` commands to validate or rewrite stale
  resource manifest checksums while preserving manifest formatting.
- `create-dw` generated resource-checksum pre-commit hook and installer script;
  the `precommit` component also runs the resource-hash check.

### Changed

- Released the SDK, sample, mock services, debugger and `create-dw` at `2.0.0`;
  default `requires_sdk` / create-dw `--sdk-range` is now `>=2.0,<3.0`.
- Merged Instruction into Prompt as one resource kind; prompt/instruction content
  now lives under `prompts/` (for example `prompts/instructions/<name>`), and
  `ResourceKind.INSTRUCTION`/`instruction` resource ids were removed.
- Safer defaults: `llm.enabled` and `mcp.enabled` now default to `false` with
  empty endpoint/model values; enabling them requires explicit configuration.
- `create-dw` generated configs keep LLM/MCP disabled by default and no longer
  leave unused integration env references unresolved.
- `ConfigLoader` no longer treats env vars used only as `${VAR}` references as
  top-level configuration overrides (fixes `DW_*` reference names).
- `DWPackage.compute_compatibility_id()` now includes skill and AGENTS.md
  fingerprints.
- Skills are now manifest-declared `ResourceKind.SKILL` resources under
  `resources/<capability>/skills/`; `load_skills()` prefers resources and keeps
  legacy `skills/` / `.agents/skills/` fallback. Sample skill moved into the
  product-advisor capability resources.
- Project license changed from proprietary to MIT, including package metadata.
- Documentation audit: compressed the tech-debt register to current status,
  moved the historical implementation plan out of the shipped docs, updated
  release/requirements baselines and refreshed debugger capabilities.
- Regenerated `docs/api/reference.md` without inherited Pydantic/base-class
  docstrings.

### Removed

- `ResourceKind.INSTRUCTION` and the `instruction`/`instructions` resource id
  prefixes; resource manifests using them must migrate to `prompts/instructions/<name>`.
- Unused internal `dw_sdk.context` re-export module (not part of the stable API).

### Upgrade notes

- Update DW packages to `requires_sdk=">=2.0,<3.0"`.
- Replace manifest `instruction` entries with `prompts/instructions/<name>` and
  retarget `get_text()` calls to the new resource id.

## [1.0.0] — 2026-12-03

First stable developer release.

### Highlights

- Frozen public API for DW authors.
- `DWPackage.api_version` and `requires_sdk` compatibility enforcement.
- Golden DW and second internal pilot DW compatibility checks.
- DW starter guide, API stability policy and release gates.
- Stable async invocation, Flowable, artifact, MCP, resource-schema,
  observability and HA foundations from the 0.2 pilot.

### Compatibility

- Stable APIs follow semantic versioning for the `1.x` line.
- Breaking changes to stable APIs are reserved for `2.0`.
- DW packages should pin `requires_sdk=">=1.0,<2.0"`.

## [1.0.0-rc.1] — 2026-12-03

### Added

- API stability contract (`docs/API_STABILITY.md`).
- `DWPackage.api_version` and `requires_sdk` validation.
- Golden DW compatibility test in CI.
- Second internal pilot DW fixture.
- DW starter guide and 1.0 release checklist.

### Changed

- SDK, sample, mock services and debugger versioned at `1.0.0rc1`.
- Compatibility fingerprint includes SDK compatibility metadata.

## [0.2.0] — 2026-12-03

### Added

- Durable async invocation queue (`POST /v1/invocations?mode=async`) with polling
  and allowlisted webhook callbacks.
- Multi-replica HA Compose overlay, pod-kill/DB-restart smoke, chaos script and
  nightly HA/chaos workflow.
- Prometheus `/metrics`, DB query instrumentation, alert rules and Grafana
  dashboard assets.
- HTTP(S) artifact provider compatible with S3 presigned URLs.
- MCP Streamable HTTP JSON-RPC transport (initialize/session/JSON/SSE/tools.call).
- JSON Schema output mode for structured LLM responses.
- Generated API reference and OpenAPI snapshot with CI freshness checks.
- Node retry policies and lifecycle hooks.
- LLM/MCP child trace spans and trace retention.
- Evaluation baseline/candidate regression comparison (`eval-compare`).
- Mock workspace JSON-file durability.
- Release docs, changelog and supply-chain workflow.

### Changed

- Execution transitions are enforced by both stores; terminal states are
  immutable and retry requires an explicit policy.
- Error normalization separates contract validation from programming/data
  execution failures.
- Resource manifests require immutable `sha256` hashes; Graph input/output can
  pin JSON Schema resources.
- Correlation IDs are execution-scoped in sample flows and mock services.
- Python services and sample/mock packages are versioned at `0.2.0`.

### Security

- API token auth and scopes, request limits and in-process rate limiting.
- Event HMAC rotation with previous secrets.
- Optional Fernet encryption for event payloads at rest.
- Container base images and external Compose images pinned by digest.
- Runtime image installs from the frozen `uv.lock`.
- Debug traces are opt-in, token-protected and retention-bounded.

### Notes

- Delivery remains at-least-once; use execution IDs and idempotency keys for
  deduplication.
- Flowable owns BPMN orchestration; LangGraph owns Graph checkpoints.
- The debugger is read-only by default; Flowable write actions remain future work.

[0.2.0]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/v0.2.0
[2.0.0]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/v2.0.0
[2.0.1]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/v2.0.1
