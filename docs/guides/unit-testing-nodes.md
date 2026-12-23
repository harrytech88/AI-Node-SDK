# Unit testing Nodes

This guide shows how to unit test one Node in isolation, without the AI Node
Service, PostgreSQL, Flowable, a live LLM, or a live MCP/tool server.

Use this for the **UT** layer. Keep `eval-node`, `eval`, and the all-in-one stack
for contract, golden-dataset, IT, and SIT layers.

## 1. Choose the right layer

| Layer | Tool | Network/DB? | Purpose |
|---|---|---|---|
| Node UT | `NodeTestHarness` + pytest | No | One Node's logic, prompts, tools, artifacts, errors |
| Offline Node dataset | `run_node_case` / `eval-node` | Config-dependent | Golden cases and regression checks |
| Graph evaluation | `run_graph_cases` / `eval` | Config-dependent | Whole-Graph output and regression checks |
| IT / SIT | Service + real or mock endpoints | Yes | HTTP, events, Flowable, persistence, retries |

`eval-node` builds real `OpenAIProvider`/`MCPToolClient` clients from `dw.yaml`.
That is useful for IT/SIT or golden evaluation against test endpoints, but it is
not a substitute for network-free Node UT.

## 2. `NodeTestHarness`

`dw_sdk.testing.NodeTestHarness` builds:

- a real `AttemptScope` and `NodeContext`;
- `run_node` lifecycle: input validation, output validation, hooks, retry policy;
- a deterministic `ScriptedLLMProvider` when `llm_responses` is given;
- a `FakeToolInvoker` with scripted results and call recording;
- a local artifact store (temporary by default, or `artifacts_dir`);
- optional package resources (`package=` or `resources=`);
- package skills/AGENTS.md (`package=` or explicit `skills=` / `agents_md=`);
- optional process memory (`memory=` store or `memory_settings=`).

With no LLM responses or tools, the harness leaves LLM disabled and tools empty,
so accidental external calls fail explicitly.

### Simple pure-logic Node

```python
from pydantic import BaseModel

from dw_sdk import BaseNode, NodeContext
from dw_sdk.testing import NodeTestHarness


class HelloInput(BaseModel):
    name: str


class HelloOutput(BaseModel):
    message: str


class HelloNode(BaseNode[HelloInput, HelloOutput]):
    node_id = "hello"
    input_schema = HelloInput
    output_schema = HelloOutput

    async def execute(self, input: HelloInput, context: NodeContext) -> HelloOutput:
        context.check_active()
        return HelloOutput(message=f"Hello {input.name}")


async def test_hello_node() -> None:
    with NodeTestHarness() as harness:
        result = await harness.run(HelloNode(), {"name": "Ada"})
    assert result == {"message": "Hello Ada"}
```

### AI Node with prompt resource, LLM, tool and artifact

```python
import json

from pydantic import BaseModel, Field

from dw_sdk import BaseNode, NodeContext


class Question(BaseModel):
    customer_id: str
    text: str


class Draft(BaseModel):
    answer: str
    confidence: float = Field(ge=0, le=1)


class AnswerOutput(BaseModel):
    answer: str
    confidence: float
    artifact: dict


class AnswerNode(BaseNode[Question, AnswerOutput]):
    node_id = "answer"
    input_schema = Question
    output_schema = AnswerOutput

    async def execute(self, input: Question, context: NodeContext) -> AnswerOutput:
        context.check_active()
        system = context.resources.get_text("my-dw", "prompts/system", "1.0")
        structured = await context.llm.generate_structured(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": input.text},
            ],
            Draft,
            timeout=context.deadline.remaining(),
        )
        tool = await context.call_tool(
            "crm.lookup",
            {"customer_id": input.customer_id},
            operation="lookup",
        )
        artifact = await context.artifacts.write(
            f"{tool.content['status']}:{structured.value.answer}".encode("utf-8"),
            filename="answer.txt",
            content_type="text/plain",
        )
        return AnswerOutput(
            answer=structured.value.answer,
            confidence=structured.value.confidence,
            artifact=artifact.model_dump(mode="json"),
        )
```

Test it without any network:

```python
import json

from dw_sdk.testing import NodeTestHarness
from my_dw.main import create_package


async def test_answer_node(tmp_path) -> None:
    with NodeTestHarness(
        package=create_package(),
        artifacts_dir=tmp_path / "artifacts",
        llm_responses=[json.dumps({"answer": "active", "confidence": 0.9})],
        tools={"crm.lookup": {"status": "active"}},
        execution_id="exec-1",
    ) as harness:
        result = await harness.run(
            AnswerNode(),
            {"customer_id": "c1", "text": "What is my status?"},
        )

    assert result["answer"] == "active"
    assert result["confidence"] == 0.9
    assert result["artifact"]["uri"].startswith("file://generated/")
    assert harness.provider.calls[0]["messages"][0]["role"] == "system"
    assert harness.tools.calls == [
        ("crm.lookup", {"customer_id": "c1"}, "exec-1:answer:lookup")
    ]
```

Notes:

- `package=create_package()` gives the Node the real versioned resources.
  Without a package/resources argument, the harness provides an empty
  `test-package` resolver.
- `llm_responses` accepts `str` or a list of strings. For structured output,
  put the JSON string the model would return.
- `artifacts_dir=tmp_path / "artifacts"` keeps test artifacts under pytest's
  temp directory. If omitted, the harness creates and cleans its own temp dir.
- `AnswerNode()` can be passed as an instance or as the class.
- `harness.provider` is `ScriptedLLMProvider | None`; `.calls` records messages,
  model and response format.
- `harness.tools.calls` records `(tool, arguments, idempotency_key)`.

## 3. Test side-effect and idempotency behavior

`call_tool` uses a stable key: `execution_id:node_id:operation`.

```python
async def test_tool_idempotency_key(tmp_path) -> None:
    with NodeTestHarness(
        tools={"teams.send_message": {"message_id": "m1"}},
        execution_id="exec-42",
    ) as harness:
        await harness.run(SendNode(), {"employee_id": "e1"})

    assert harness.tools.calls[0][2] == "exec-42:send-message:send-teams"
```

If the Node passes an explicit `idempotency_key=`, that value is recorded
instead.

## 4. Test validation, business and technical errors

```python
import pytest

from dw_sdk import BusinessError, TechnicalError


async def test_business_error() -> None:
    with NodeTestHarness() as harness:
        with pytest.raises(BusinessError) as error:
            await harness.run(RejectNode(), {"amount": -1})
    assert error.value.code == "POLICY_REJECTED"


async def test_disabled_llm_fails_explicitly() -> None:
    with NodeTestHarness() as harness:
        with pytest.raises(TechnicalError) as error:
            await harness.run(CallsLlmNode(), {})
    assert error.value.code == "LLM_ERROR"
```

`run_node` validates `input_schema` and `output_schema`. A bad input/output is a
`VALIDATION_ERROR` technical error.

## 5. Test retry policy

`NodeTestHarness` uses the real `run_node` retry loop, so `NodeRetryPolicy` is
tested without sleeping when backoff is zero:

```python
from dw_sdk import NodeRetryPolicy

class FlakyNode(BaseNode[Input, Output]):
    retry_policy = NodeRetryPolicy(max_attempts=2, backoff_seconds=0.0)

    def __init__(self) -> None:
        self.calls = 0  # test-only instrumentation on the test instance

    async def execute(self, input, context):
        self.calls += 1
        if self.calls == 1:
            raise TechnicalError("timeout", "temporary", retryable=True)
        return Output(ok=True)


async def test_retry() -> None:
    node = FlakyNode()
    with NodeTestHarness() as harness:
        result = await harness.run(node, {})
    assert result == {"ok": True}
    assert node.calls == 2
```

## 6. Test cancellation, deadline and hooks

```python
async def test_cancellation_is_fenced() -> None:
    with NodeTestHarness(tools={"crm.lookup": {"ok": True}}) as harness:
        context = harness.make_scope().context_for("cancelled")
        context.cancellation.cancel()
        with pytest.raises(TechnicalError) as error:
            await context.call_tool("crm.lookup", {})
    assert error.value.code == "CANCELLED"


async def test_hooks() -> None:
    hooks = RecordingHooks()
    with NodeTestHarness(node_hooks=hooks) as harness:
        await harness.run(HelloNode(), {"name": "Ada"})
    assert hooks.events == ["before", "after"]
```

Use `harness.make_scope(...)` when a test needs a custom
`execution_id`, `attempt_id`, `graph_id`, deadline, cancellation handle,
input artifacts or tracer.

## 7. Lower-level test doubles

Use the individual fakes when you want to build your own scope or test a
service adapter:

```python
from dw_sdk.testing import FakeToolInvoker, ScriptedLLMProvider
from dw_sdk.testing.fakes import fake_llm, fake_tools

provider = ScriptedLLMProvider(['{"answer": "ok"}'])
tools = FakeToolInvoker({"crm.lookup": {"status": "active"}})
llm = fake_llm(['{"answer": "ok"}'])
empty_tools = fake_tools({})
```

### Agentic tool-call turns

`llm_responses` also accepts mapping entries with `tool_calls`, so agent loops
can be tested without a real model:

```python
with NodeTestHarness(
    llm_responses=[
        {
            "tool_calls": [
                {
                    "id": "call-1",
                    "name": "crm_lookup",  # provider-safe name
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
        catalog=ToolCatalog([ToolSpec(name="crm.lookup", input_model=CustomerLookup)]),
        messages="Check customer c1",
    )
```

See [`agentic-tools.md`](agentic-tools.md) for the full API.

## 8. What to unit test per Node

At minimum, for each AI Node:

- happy path with deterministic LLM/tool responses;
- prompt resource version/hash usage;
- input and output schema validation;
- structured-output JSON handling;
- tool arguments and idempotency key;
- business error vs technical error;
- retry behavior for retryable errors;
- cancellation/deadline checks;
- artifact read/write limits and metadata;
- no unexpected tool/LLM call when a guard rejects the request.

Graph-level behavior (routing, suspension, HITL, event resume, checkpointing)
belongs in Graph/IT/SIT tests.

## 9. CI example

```bash
uv run pytest tests/test_nodes -q
uv run ruff check .
uv run mypy src
```

Keep Node UT fast and offline. If a test needs a real service, database or
network endpoint, it belongs in IT/SIT or the all-in-one stack, not this suite.

## 10. Related APIs

- `dw_sdk.testing.NodeTestHarness`
- `dw_sdk.testing.fakes.FakeToolInvoker`
- `dw_sdk.testing.fakes.ScriptedLLMProvider`
- `dw_sdk.testing.fakes.fake_llm`
- `dw_sdk.testing.fakes.fake_tools`
- `dw_sdk.node.runner.run_node`
- `dw_sdk.evaluation.runner.run_node_case`
