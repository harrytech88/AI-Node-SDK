# DW starter guide

Minimal path for a team building a Digital Worker on `dw-sdk`.

> You can generate this structure with:
>
> ```bash
> uvx create-dw my-dw
> ```
>
> If the SDK is unpublished and the DW must be self-contained, use vendored mode:
>
> ```bash
> create-dw my-dw --sdk-mode vendored --sdk-path ../DW-AI-NODE-SDK
> ```
>
> Vendored mode copies `dw_sdk` and `ai_node_service` into the project and removes
> the `dw-sdk` dependency. It is a fixed snapshot: update it with
> `scripts/update-vendored-sdk.sh` and review the diff. See
> `tools/create-dw/README.md` for templates, SDK modes and components.

## 1. Package metadata

```python
from pathlib import Path

from dw_sdk import DWPackage, GraphSpec, PackageResourceResolver, ResumeMode

def create_package() -> DWPackage:
    root = Path(__file__).parent
    resolver = PackageResourceResolver(root / "resources")
    resolver.load_all()
    return DWPackage(
        package_id="my-dw",
        version="1.0.0",
        api_version="dw-sdk/v1",
        requires_sdk=">=1.0,<2.0",
        graphs={
            "hello": GraphSpec(
                graph_id="hello",
                builder=build_hello,
                description="Minimal DW graph",
                allowed_resume_modes=frozenset(
                    {ResumeMode.EVENT, ResumeMode.FLOWABLE}
                ),
            )
        },
        resources=resolver,
    )
```

`requires_sdk` is checked at load time. A DW built for `1.x` will fail fast on an
incompatible SDK instead of running with undefined behaviour.

## 2. Node

```python
from pydantic import BaseModel
from dw_sdk import BaseNode, NodeContext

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
```

Use `context.call_tool()` for side effects:

```python
result = await context.call_tool(
    "teams.send_message",
    {"employee_id": input.name, "text": "hello"},
    operation="send-hello",
)
```

The helper adds cancellation fencing and a stable idempotency key.

## 3. Resource manifest

Every resource requires `sha256`:

```yaml
apiVersion: dw-sdk/v1
kind: Capability
metadata:
  id: my-dw
resources:
  prompts:
    system:
      path: prompts/system.md
      version: "1.0"
      sha256: "<64 lowercase hex characters>"
      media_type: text/markdown
```

Generate the hash:

```bash
sha256sum resources/my-dw/prompts/system.md
```

The manifest is validated at package load; a hash mismatch fails fast.

## 4. Testkit

```python
from dw_sdk.testing.fakes import FakeToolInvoker, ScriptedLLMProvider

tools = FakeToolInvoker({"teams.send_message": {"message_id": "m1", "thread_id": "t1"}})
llm = ScriptedLLMProvider(['{"answer": "ok"}'])
```

Use `FakeToolInvoker` and `ScriptedLLMProvider` for unit tests. Use the all-in-one
stack for event/Flowable/DB integration tests.

## 5. Local stack

```bash
docker compose -f docker-compose.all.yml up -d --build
uv run ai-node-service serve \
  --config example/dw.yaml \
  --package sample_dw.main:create_package
```

## 6. Upgrade rules

- Depend only on stable imports from `docs/API_STABILITY.md`.
- Do not import `ai_node_service.*` or SDK internals.
- Pin `requires_sdk` to the released major/minor range.
- Run the golden DW test after every SDK upgrade:

```bash
uv run pytest example/tests/test_sdk_compatibility.py -q
```

- Read `CHANGELOG.md` before upgrading a minor version.
- Keep resource content immutable: changing content requires a new version + hash.

## 7. Release readiness

Before shipping a DW:

- [ ] `DWPackage.validate()` passes.
- [ ] `requires_sdk` matches the deployed SDK.
- [ ] Unit tests use fakes, not live services.
- [ ] Event/HITL/Flowable E2E passes.
- [ ] Resource hashes are committed.
- [ ] Upgrade/rollback runbook exists.
