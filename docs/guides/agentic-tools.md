# Agentic tools and MCP

This guide covers the SDK's agentic building blocks:

- `ToolSpec` / `ToolCatalog` for package-local tool contracts;
- LLM tool calling through `LLMService.generate(..., tools=...)`;
- `run_agent_loop()` for a bounded multi-step tool loop;
- MCP `tools/list` discovery;
- multi-server MCP routing.

Use explicit Graph Nodes for deterministic workflows. Use the agent loop when the
model should choose which tool to call and how many steps to take.

For package skills and `AGENTS.md` instructions used by Nodes/agent loops, see
[`skills-and-agents-md.md`](skills-and-agents-md.md). For shared process memory
across multiple Flowable AI Nodes, see [`process-memory.md`](process-memory.md).

## 1. ToolSpec and ToolCatalog

A `ToolSpec` defines one tool's logical name, description and argument schema.

```python
from pydantic import BaseModel, Field

from dw_sdk import ToolSpec


class LookupArgs(BaseModel):
    customer_id: str = Field(min_length=1)


crm_lookup = ToolSpec(
    name="crm.lookup",
    description="Look up a customer by customer id.",
    input_model=LookupArgs,
    side_effect=False,
)
```

Rules:

- `ToolSpec.name` is the logical/MCP tool name.
- `effective_llm_name` is the provider-safe function name. Dots are converted:
  `crm.lookup` → `crm_lookup`. Pass `llm_name=...` explicitly if needed.
- Provide either `input_model` or `input_schema`, not both.
- `input_model` produces JSON Schema from Pydantic and validates arguments with
  Pydantic.
- `input_schema` accepts an explicit JSON Schema object (used for MCP-discovered
  tools) and validates arguments with JSON Schema Draft 2020-12.
- `side_effect` and `metadata` are descriptive fields for your own policy/audit
  conventions; the SDK does not automatically block side-effect tools.
- A `ToolSpec` is package-local, not a central registry.

Group tools in a `ToolCatalog`:

```python
from dw_sdk import ToolCatalog

catalog = ToolCatalog([crm_lookup, kb_search])
assert catalog.names() == ["crm.lookup", "kb.search"]
assert catalog.llm_names() == ["crm_lookup", "kb_search"]
assert catalog.resolve("crm_lookup") is crm_lookup
assert catalog.select(["crm_lookup"]).names() == ["crm.lookup"]
```

`ToolCatalog` rejects duplicate logical names and duplicate LLM-safe names.

## 2. LLM tool calling

Pass `ToolSpec` objects (or raw OpenAI-compatible tool mappings) to
`LLMService.generate()`:

```python
response = await context.llm.generate(
    [
        {"role": "system", "content": "Use tools when needed and cite facts."},
        {"role": "user", "content": "Is customer c1 active?"},
    ],
    tools=[crm_lookup],
    tool_choice="auto",
    timeout=context.deadline.remaining(),
)

if response.tool_calls:
    call = response.tool_calls[0]
    # call.id, call.name (LLM-safe name), call.arguments (dict)
else:
    final_answer = response.text
```

`LLMResponse` now has:

```python
text: str
tool_calls: list[ToolCall]  # each has id, name, arguments
finish_reason: str | None
usage: ...
```

Notes:

- `tools` is additive; existing text/structured/stream calls are unchanged.
- `OpenAIProvider` forwards `tools` and `tool_choice` to the OpenAI-compatible
  gateway and parses `message.tool_calls`. Malformed JSON arguments are treated as
  a retryable LLM error.
- `generate_structured()` remains the best choice for single-step classification,
  extraction or deterministic decision contracts.
- `tool_choice` accepts provider values such as `"auto"` or a provider-specific
  mapping.
- LLM tool calling requires `llm.enabled: true` with a real endpoint. LLM/MCP are
  disabled by default in SDK config.

## 3. Agent loop helper

`run_agent_loop()` runs a bounded LLM ↔ tool loop inside one Node or Graph step.
It uses `context.llm` and `context.call_tool()`, so tracing, cancellation,
deadlines, retries and idempotency behave like other SDK calls.

```python
from typing import Any

from pydantic import BaseModel

from dw_sdk import BaseNode, NodeContext, ToolCatalog, ToolSpec, run_agent_loop


class AgentAnswer(BaseModel):
    answer: str


class AgentInput(BaseModel):
    question: str


class SupportAgentNode(BaseNode[AgentInput, AgentAnswer]):
    node_id = "support-agent"
    input_schema = AgentInput
    output_schema = AgentAnswer

    async def execute(self, input: AgentInput, context: NodeContext) -> AgentAnswer:
        context.check_active()
        result = await run_agent_loop(
            context=context,
            catalog=ToolCatalog([crm_lookup, kb_search]),
            messages=[
                {
                    "role": "system",
                    "content": "Answer using approved tools. Do not invent customer facts.",
                },
                {"role": "user", "content": input.question},
            ],
            max_steps=6,
        )
        return AgentAnswer(answer=result.text)
```

`run_agent_loop()` parameters:

- `context`: current `NodeContext`.
- `catalog`: `ToolCatalog` or sequence of `ToolSpec`.
- `messages`: initial messages or a user-message string.
- `max_steps`: maximum LLM turns (default 6). Exceeding it raises
  `TechnicalError` with code `AGENT_MAX_STEPS`.
- `model`, `temperature`, `max_tokens`: optional per-call overrides.
- `tool_choice`: optional provider value passed with the tool definitions.
- `operation_prefix`: prefix for per-call idempotency operations.
- `tool_error_mode`:
  - `"raise"` (default): abort on tool or argument validation errors.
  - `"return"`: send safe error info back to the model as a tool result so it can
    recover or answer without the tool.

Result:

```python
result.text          # final assistant text
result.steps         # number of LLM turns used
result.tool_calls    # list of ToolExecution records
result.messages      # final transcript including assistant/tool messages
```

Each `ToolExecution` records `tool_call_id`, `tool`, `arguments`, `content`,
`metadata`, `error` and `duration_ms`.

### Idempotency

The loop calls:

```text
context.call_tool(spec.name, validated_args, operation=f"{prefix}:{step}:{index}:{tool}")
```

so repeated calls in one Node get distinct stable keys:

```text
execution_id:node_id:agent:1:0:crm.lookup
```

Calls in the same turn are executed sequentially. If a downstream tool has side
effects, keep it idempotent on the supplied key; the SDK's at-least-once rule
still applies.

### Error handling

By default, an unknown tool or invalid arguments fail the Node with a
`TechnicalError`. For exploratory agents you can opt into returning a safe error
object to the model:

```python
result = await run_agent_loop(
    context=context,
    catalog=catalog,
    messages="Find the order status",
    tool_error_mode="return",
)
if result.tool_calls and result.tool_calls[0].error:
    context.logger.warning(
        "agent tool failed",
        extra={"error_code": result.tool_calls[0].error.get("code")},
    )
```

Do not enable `return` for tools where a failed call must stop the business
process; use explicit routing/HITL or validate inside the tool.

## 4. MCP `tools/list`

`MCPToolClient.list_tools()` discovers tools over the **Streamable HTTP**
transport:

```python
tools = await mcp_client.list_tools()  # allowed tools only by default
# tools: list[ToolSpec] with input_schema populated from inputSchema
```

For configuration/discovery, include tools outside the current allowlist:

```python
discovered = await mcp_client.list_tools(allowed_only=False)
catalog = ToolCatalog(discovered)
```

Behavior:

- calls `initialize` / `notifications/initialized` as needed;
- sends JSON-RPC `tools/list`, following `nextCursor` pagination;
- maps MCP `name`, `description`, `inputSchema` to `ToolSpec`;
- filters by `allowed_tools` unless `allowed_only=False`;
- validates results with JSON Schema before tool execution.

`platform_http` has no discovery contract. Calling `list_tools()` on that
transport raises `TOOL_LIST_UNSUPPORTED`; declare `ToolSpec` objects locally for
`platform_http` tools.

## 5. Multi-server MCP router

Configure multiple servers under `mcp.servers`:

```yaml
mcp:
  enabled: true
  servers:
    crm:
      transport: mcp_streamable_http
      base_url: ${CRM_MCP_URL}
      allowed_tools:
        - crm.lookup
    kb:
      transport: platform_http
      base_url: ${KB_MCP_URL}
      allowed_tools:
        - kb.search
```

Rules:

- `mcp.servers` is mutually exclusive with legacy top-level `mcp.base_url`,
  `mcp.allowed_tools` and `mcp.token`.
- Every server requires a `base_url`.
- A tool may be routed to only one server. Duplicate routes fail config
  validation.
- `allowed_tools` is still the authoritative allowlist; a server with an empty
  list routes no tools.
- Routing is by exact logical tool name declared in `allowed_tools`.
- The service constructs `MCPToolRouter` automatically when `mcp.servers` is
  present; Nodes keep calling `context.call_tool(...)` unchanged.
- `MCPToolRouter.routes` maps each tool to its server name.
- `MCPToolRouter.list_tools()` merges discovered tools and adds
  `metadata["mcp_server"]`. A `platform_http` server has no discovery contract,
  so declare its `ToolSpec` objects locally.
- `create_mcp_tool_invoker(settings)` is available for custom service wiring.

Manual construction:

```python
from dw_sdk import MCPToolRouter
from dw_sdk.config.schemas import MCPServerSettings

router = MCPToolRouter(
    {
        "crm": MCPServerSettings(
            transport="mcp_streamable_http",
            base_url="https://crm-mcp.example",
            allowed_tools=["crm.lookup"],
        ),
        "kb": MCPServerSettings(
            base_url="https://kb-mcp.example",
            allowed_tools=["kb.search"],
        ),
    }
)
```

## 6. Testing agent loops

`NodeTestHarness` supports scripted tool-call responses. A response can be a
string (text) or a mapping with `tool_calls`:

```python
from dw_sdk import ToolCatalog, ToolSpec, run_agent_loop
from dw_sdk.testing import NodeTestHarness
from pydantic import BaseModel


class LookupArgs(BaseModel):
    customer_id: str


spec = ToolSpec(name="crm.lookup", input_model=LookupArgs)

with NodeTestHarness(
    execution_id="exec-agent",
    llm_responses=[
        {
            "tool_calls": [
                {
                    "id": "call-1",
                    "name": "crm_lookup",  # LLM-safe name
                    "arguments": {"customer_id": "c1"},
                }
            ]
        },
        "Customer c1 is active.",
    ],
    tools={"crm.lookup": {"status": "active"}},
) as harness:
    context = harness.make_scope().context_for("agent")
    result = await run_agent_loop(
        context=context,
        catalog=ToolCatalog([spec]),
        messages="Check customer c1",
    )

assert result.text == "Customer c1 is active."
assert result.tool_calls[0].tool == "crm.lookup"
assert harness.tools.calls[0][2] == "exec-agent:agent:agent:1:0:crm.lookup"
assert harness.provider.calls[0]["tools"][0]["function"]["name"] == "crm_lookup"
```

Use `{"tool_calls": [...]}` for model-chosen tools and plain strings for final
answers. The harness also records the tool schemas sent to the provider in
`harness.provider.calls`.

## 7. Recommended patterns

- Keep tool descriptions small and precise; validate arguments with Pydantic.
- Keep high-risk/side-effect tools behind explicit approval Nodes/HITL.
- Use `tool_error_mode="raise"` for business-critical tools and `"return"` for
  exploratory assistants.
- Set a small `max_steps` and rely on the Node deadline for overall budget.
- Prefer deterministic Graph Nodes when the sequence of tools is known; use
  `run_agent_loop()` only where tool selection is genuinely dynamic.
- If tools live on multiple servers, use one router with explicit allowlists and
  unique tool names.
- Test every tool loop offline with `NodeTestHarness` before IT/SIT.

## 8. Related APIs

- `dw_sdk.ToolSpec`
- `dw_sdk.ToolCatalog`
- `dw_sdk.ToolCall`
- `dw_sdk.run_agent_loop`
- `dw_sdk.AgentLoopResult`
- `dw_sdk.ToolExecution`
- `dw_sdk.MCPToolClient.list_tools`
- `dw_sdk.MCPToolRouter`
- `dw_sdk.config.schemas.MCPServerSettings`
- `dw_sdk.llm.service.LLMService.generate`
- `dw_sdk.testing.NodeTestHarness`
