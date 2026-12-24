# API Stability & Compatibility

This document defines what DW authors may depend on, and what may change.

## Release train

- `0.x`: internal preview; no compatibility guarantee.
- `1.x`: previous developer release line.
- `2.x`: current developer release; stable APIs below are backward compatible.
- `3.0`: only place for breaking changes to stable APIs.

## Stable API

DW packages may depend on these imports and behaviours.

### Nodes and Graphs

- `dw_sdk.BaseNode`
- `dw_sdk.FunctionNode`
- `dw_sdk.NodeContext`
- `dw_sdk.NodeHooks`
- `dw_sdk.NodeRetryPolicy`
- `dw_sdk.run_node`
- `dw_sdk.execution.scope.GraphServices`
- `dw_sdk.execution.scope.AttemptScope`
- `dw_sdk.execution.scope.scope_from_config`
- `dw_sdk.package.GraphSpec`
- `dw_sdk.package.DWPackage`
- `dw_sdk.package.ResourceRef`
- `dw_sdk.resources.manifest.PackageResourceResolver`
- `dw_sdk.integrations.langgraph.as_langgraph_node`
- `dw_sdk.integrations.langgraph.suspend`
- `dw_sdk.integrations.langgraph.request_human_decision`

### Services and protocols

- `dw_sdk.LLMService` (including tool calling via `generate(..., tools=...)`)
- `dw_sdk.OpenAIProvider`
- `dw_sdk.ToolCall`
- `dw_sdk.MCPToolClient` (including Streamable HTTP `list_tools()`)
- `dw_sdk.MCPToolRouter`
- `dw_sdk.ToolResult`
- `dw_sdk.ArtifactStore`
- `dw_sdk.ArtifactRef`
- `dw_sdk.LocalArtifactStore`
- `dw_sdk.HttpArtifactStore`
- `dw_sdk.create_artifact_store`
- `dw_sdk.Telemetry`
- `dw_sdk.setup_telemetry`

### Contracts and errors

- `dw_sdk.GraphInvocation`
- `dw_sdk.GraphResult`
- `dw_sdk.ExecutionMetadata`
- `dw_sdk.InboundEvent`
- `dw_sdk.ResumeRequest`
- `dw_sdk.SuspensionReceipt`
- `dw_sdk.ErrorInfo`
- `dw_sdk.BusinessError`
- `dw_sdk.TechnicalError`
- `dw_sdk.ResultStatus`
- `dw_sdk.ResumeMode`
- `dw_sdk.SuspensionMode`

### Configuration and helpers

- `dw_sdk.ConfigLoader`
- `dw_sdk.CoreSettings`
- `dw_sdk.load_settings`
- `dw_sdk.ContextBuilder`
- `dw_sdk.PromptBuilder`
- `dw_sdk.JSONParser`
- `dw_sdk.AIJudge`
- `dw_sdk.JudgeVerdict`
- `dw_sdk.ToolSpec`
- `dw_sdk.ToolCatalog`
- `dw_sdk.run_agent_loop`
- `dw_sdk.AgentLoopResult`
- `dw_sdk.ToolExecution`
- `dw_sdk.SkillSpec`
- `dw_sdk.SkillCatalog`
- `dw_sdk.load_skills`
- `dw_sdk.AgentsDocument`
- `dw_sdk.AgentsInstructions`
- `dw_sdk.load_agents_md`
- `dw_sdk.NodeContext.skills`
- `dw_sdk.NodeContext.agents_md`
- `dw_sdk.NodeContext.agent_instructions`
- `dw_sdk.MemoryScope`
- `dw_sdk.MemoryEntry`
- `dw_sdk.MemoryQuery`
- `dw_sdk.MemoryContext`
- `dw_sdk.MemoryStore`
- `dw_sdk.MemoryService`
- `dw_sdk.InMemoryMemoryStore`
- `dw_sdk.NodeContext.memory`
- `dw_sdk.testing.fakes.FakeToolInvoker`
- `dw_sdk.testing.fakes.ScriptedLLMProvider`
- `dw_sdk.testing.NodeTestHarness`

### Wire and runtime contracts

- HTTP routes under `/v1`.
- Event envelope fields and HMAC signature semantics.
- Correlation semantics: one waiting correlation per `(correlation_id, event_type)`.
- Terminal output replay semantics.
- Error taxonomy: `category`, `code`, `retryable`.
- Flowable variables: existing names and meaning; new variables are additive.
- Resource manifest `apiVersion: dw-sdk/v1`.
- `DWPackage.skills` / `DWPackage.agents_md` are included in the compatibility
  fingerprint and exposed through `NodeContext`.
- Process memory scope resolution: explicit `memory_scope` →
  `flowable_process_instance_id` → `execution_id`.
- Config keys documented in `dw_sdk.config.schemas`, including `memory.*`.

## Beta API

May change in a minor release with a deprecation notice:

- `dw_sdk.evaluation.regression`
- async webhook payload details
- debugger HTTP endpoints under `/api`
- mock service contracts

## Internal API

No compatibility guarantee. Do not import from DW packages:

- `ai_node_service.*`
- `dw_sdk.execution.memory` / `dw_sdk.execution.persistence`
- `dw_sdk.observability.*` internals
- `dw_sdk.resources.manifest` internals beyond the public resolver
- `mockup-services/*`
- `tools/dw-debugger` internals

## DW package metadata

Every `DWPackage` declares:

```python
DWPackage(
    package_id="my-dw",
    version="2.0.0",
    api_version="dw-sdk/v1",
    requires_sdk=">=2.0,<3.0",
    graphs={...},
    resources=resolver,
)
```

The SDK validates both at load:

- unsupported `api_version` → fail fast;
- installed SDK outside `requires_sdk` → fail fast with an upgrade message.

## Change rules for 2.x

Allowed:

- adding optional fields with safe defaults;
- adding new providers/adapters;
- adding new event types and Flowable variables;
- adding new HTTP routes or response fields;
- adding new config keys with defaults;
- improving error messages and metrics;
- adding new Node hooks/policies as opt-in.

Not allowed in 2.x:

- renaming/removing stable classes, functions or parameters;
- changing existing default semantics;
- changing event/correlation meaning;
- changing Flowable variable names/meaning;
- tightening validation in a way that rejects previously valid data;
- changing resource manifest `dw-sdk/v1` semantics.

## Migrating from 1.x to 2.0

- Update packages to `requires_sdk=">=2.0,<3.0"`.
- Replace manifest `instruction` resources with `prompts/instructions/<name>`
  and update `get_text()`/resource references.
- Skills may be declared as `skills/...` resources under `resources/`; legacy
  `skills/` and `.agents/skills/` directories remain supported as fallback.

## Deprecation

- Announce deprecation in docs + warning.
- Keep deprecated stable API for at least one minor release.
- Provide a migration note.
- Remove only in the next major.

## Upgrade contract

Before a new minor release, CI must run the golden DW compatibility test and
at least one pilot DW against the new SDK. The golden DW lives in
`example/tests/test_sdk_compatibility.py` and uses only stable APIs.
