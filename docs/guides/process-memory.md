# Process-scoped AI memory

The SDK provides package/process-scoped memory so multiple AI Nodes or Graph
executions orchestrated by Flowable can share facts, decisions, summaries and
messages while still keeping context small.

Memory is explicit and curated. It is **not** a replacement for:

- Flowable process variables and routing;
- LangGraph Graph state/checkpoints;
- the execution/correlation ledger;
- raw prompt/response logging.

## 1. Scope

`MemoryScope` contains `package_id` and `scope_id`. The default resolution order
is:

1. explicit `memory_scope` in execution metadata;
2. `flowable_process_instance_id` → `process:<id>`;
3. fallback → `execution:<execution_id>`.

Thus all Flowable tasks in one process instance share the same memory scope,
while different processes and different DW packages are isolated.

HTTP callers can set:

```json
{
  "graph_id": "my-graph",
  "input": {},
  "metadata": {
    "memory_scope": "customer:abc-123"
  }
}
```

Flowable can pass either a `memory_scope` task variable or rely on the normal
`process_instance_id` mapping.

## 2. Configuration

```yaml
memory:
  enabled: false          # safe default
  backend: memory         # memory | postgres
  dsn: ""                 # fallback to database.dsn
  max_entries: 100
  max_context_chars: 20000
  max_entry_chars: 4000
  retention_days: 30
```

Behavior:

- `enabled: false`: `context.memory.enabled` is false; `load()` returns an empty
  `MemoryContext`; `remember()`/`forget()` raise `MEMORY_DISABLED`.
- `backend: memory`: non-durable; allowed only for `local`, `test`, `dev`,
  `development`. Production environments must use `postgres`.
- `backend: postgres`: uses `memory.dsn`, or `database.dsn` when `memory.dsn`
  is empty. Table `dw_memory_entries` is created by the service schema
  migrations.
- `max_entries`, `max_context_chars` bound context size.
- `max_entry_chars` rejects oversized memory writes.
- `retention_days` drives background pruning via the recovery worker.

## 3. Node API

`context.memory` is a `MemoryService` into which the SDK injects:

- current `MemoryScope`;
- `source_execution_id` and `source_node_id`;
- memory store and settings;
- telemetry.

### Remember

```python
entry = await context.memory.remember(
    "Customer prefers email contact.",
    kind="fact",
    key="customer-preferred-channel",
    tags=["preference", "customer"],
    metadata={"confidence": 0.9},
    importance=0.8,
    expires_at=None,
)
```

Parameters:

| Parameter | Meaning |
|---|---|
| `content` | Required text; trimmed and capped by `max_entry_chars` |
| `kind` | Open label: `fact`, `decision`, `summary`, `message`, `note`, etc. |
| `key` / `dedupe_key` | Idempotency key; same namespace/scope/key upserts the same entry |
| `metadata` | Small structured metadata; do not store secrets |
| `tags` | Filterable tags |
| `importance` | 0.0–1.0 priority used for context selection |
| `namespace` | Logical partition inside a scope (default `default`) |
| `expires_at` | Optional expiry |

If no key is provided and the service has a `source_execution_id`, the SDK
derives a stable dedupe key from execution, node and content to prevent
duplicate writes on retries.

### Load

```python
memory = await context.memory.load(
    kinds=["fact", "decision", "summary"],
    tags=["customer"],
    namespace=None,
    query="preferred channel",
    limit=20,
    max_chars=8000,
)
# memory is MemoryContext
# memory.entries, memory.text, memory.truncated, memory.scope
if memory.entries:
    system = "\n\n".join(
        part
        for part in [
            context.agent_instructions(skills=["support"]),
            memory.render(),
        ]
        if part
    )
```

Selection:

1. filter by package/scope, namespace, kinds, tags and case-insensitive content
   text;
2. exclude expired entries unless explicitly included by the store query;
3. sort by importance and recency;
4. fit within `max_chars` (header included);
5. expose `truncated=True` if some entries did not fit;
6. render selected entries in chronological order.

Rendered format:

```markdown
## Process memory (scope: my-dw:process:12345)

- [fact] Customer prefers email contact. [tags: preference, customer]
- [decision] Refund approved for order ord-1.
```

### Forget

```python
removed = await context.memory.forget(entry.id)
```

Use sparingly; retention/pruning is the normal cleanup path.

## 4. Storage model

`MemoryEntry` fields:

```text
id, package_id, scope_id, namespace, kind, content,
metadata, tags, importance,
source_execution_id, source_node_id, dedupe_key,
created_at, updated_at, expires_at
```

`MemoryStore` protocol:

```python
initialize() / close() / ping()
remember(entry) -> MemoryEntry
load(scope, query) -> list[MemoryEntry]
forget(scope, entry_id) -> bool
prune(retention_days=...) -> int
```

Implementations:

- `dw_sdk.memory.store.InMemoryMemoryStore` — offline tests/local.
- `ai_node_service.persistence.memory.PostgresMemoryStore` — shared durable
  backend using `dw_memory_entries` and a unique partial index for dedupe keys.

The Postgres table is additive migration `4` in `ai_node_service/persistence/postgres.py`.
Indexes cover `(package_id, scope_id, created_at)`, `(package_id, scope_id, kind)`,
`expires_at`, and dedupe uniqueness.

## 5. Flowable multi-Node flow

```text
Flowable process instance: process-123

  Task 1: graph_id=intake
    context.memory.scope == my-dw:process:process-123
    context.memory.remember("customer tier=gold", key="customer-tier")

  Task 2: graph_id=approval
    context.memory.load() -> sees customer tier=gold
    context.memory.remember("refund approved", kind="decision", key="refund")

  Task 3: graph_id=follow-up
    context.memory.load() -> sees fact + decision
```

Task 1 and Task 2 can have different `execution_id`, different attempts and run
on different replicas; they still share memory through the Flowable process
instance id. No worker lock is held while memory is read.

The sample DW includes a `process-memory` Graph with `remember-memory` and
`recall-memory` Nodes.

## 6. Testing

Use `InMemoryMemoryStore` or `InMemoryMemoryStore` via `NodeTestHarness`:

```python
from dw_sdk import InMemoryMemoryStore
from dw_sdk.testing import NodeTestHarness

with NodeTestHarness(memory=InMemoryMemoryStore()) as harness:
    result = await harness.run(
        MemoryNode(),
        {"text": "remember me"},
        execution=ExecutionMetadata(
            package_id="my-dw",
            graph_id="my-graph",
            execution_id="exec-1",
            attempt_id="attempt-1",
            flowable_process_instance_id="process-123",
        ),
    )
```

`MemoryService`/`NodeContext` tests should cover:

- scope resolution order (`memory_scope` → process id → execution id);
- shared scope across two executions with the same process id;
- isolation between different process ids/packages;
- dedupe/upsert and retry idempotency;
- filters (namespace, kind, tags, query, expiry);
- truncation/budget and oversize entry rejection;
- disabled-memory behavior: `load()` empty, `remember()` → `MEMORY_DISABLED`;
- Postgres conformance when `DW_TEST_POSTGRES_DSN` is configured.

## 7. Observability and security

- Spans: `memory.load`, `memory.remember`.
- Metrics: `memory.loads`, `memory.writes`, plus recovery/retention counters.
- Memory content is not logged or traced by default.
- Memory is isolated by `package_id + scope_id`; scopes are explicit.
- Do not store secrets/credentials in memory; use `metadata` only for safe refs.
- Use `expires_at` and `retention_days` for PII retention.
- Memory is not used for BPMN routing; Flowable remains the process owner.
- Semantic/vector search and automatic LLM summarization are future scope.

## 8. Related APIs

- `dw_sdk.MemoryScope`
- `dw_sdk.MemoryEntry`
- `dw_sdk.MemoryQuery`
- `dw_sdk.MemoryContext`
- `dw_sdk.MemoryStore`
- `dw_sdk.MemoryService`
- `dw_sdk.InMemoryMemoryStore`
- `dw_sdk.NodeContext.memory`
- `dw_sdk.config.schemas.MemorySettings`
- `ai_node_service.persistence.memory.PostgresMemoryStore`
- `docs/guides/agentic-tools.md`
- `docs/guides/skills-and-agents-md.md`
