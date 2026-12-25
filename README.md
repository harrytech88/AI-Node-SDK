# Digital Worker AI Node SDK — Python implementation

End-to-end implementation of the design in [`docs/`](docs/):

- **`ai-dw-sdk`** (`dw_sdk`) — Node contract, per-execution `NodeContext`, capability resources,
  unified configuration, error model, LLM/MCP/artifact adapters, LangGraph
  suspend/resume helpers, execution-store contracts, Flowable worker, OpenTelemetry
  and evaluation.
- **AI Node Service** — FastAPI event ingress, Graph dispatch, durable attempts,
  atomic resume claims, recovery/expiry loops, health/readiness and Flowable
  External Worker lifecycle.
- **`sample_dw`** — a runnable Digital Worker package with seven native LangGraph
  Graphs, Pydantic contracts, versioned resources, HITL, chat/email event resume,
  an agentic product advisor with AI-as-Judge, an external-DB + KB/RAG support
  flow, `AGENTS.md` + `skills/product-advisor/SKILL.md`, process-scoped memory,
  Flowable resume and Business/Technical error demos.
- **Mock platform services** — deterministic OpenAI-compatible LLM, an authorized
  MCP tool endpoint, a mock **chat web app + email inbox**, a mock **external
  business DB**, and a mock **knowledge base / RAG** service.
- **Docker Compose** — Postgres, mocks, the service and an optional Flowable 7.1
  REST image for a real BPMN demo.
- **`tools/dw-debugger`** — a standalone debug web app (not part of DW delivery)
  that visualises AI Node traces, Graph state and Flowable process activity.

Flowable owns business orchestration. LangGraph owns Graph state, interrupts and
checkpoints. The SDK/service never implements a second workflow or Graph engine.

> **Architecture map:** start with [`docs/architecture-overview/`](docs/architecture-overview/)
> (open `index.html` in a browser) for the system, SDK and DW package views.
>
> **Contributing:** see [`CONTRIBUTING.md`](CONTRIBUTING.md). API docs are generated
> in [`docs/api/`](docs/api/); release steps are in [`docs/RELEASE.md`](docs/RELEASE.md);
> the 1.0 plan is in [`docs/RELEASE_1.0_PLAN.md`](docs/RELEASE_1.0_PLAN.md), API
> stability rules are in [`docs/API_STABILITY.md`](docs/API_STABILITY.md), and the
> developer starter guide is in [`docs/guides/dw-starter.md`](docs/guides/dw-starter.md);
> changes are tracked in [`CHANGELOG.md`](CHANGELOG.md); the project is released
> under the [MIT License](LICENSE).
>
> **Run guide:** step-by-step Docker/local commands, all scenario commands and
> troubleshooting live in [`docs/guides/run-guide.md`](docs/guides/run-guide.md).
>
> **Debug guide:** [`docs/guides/debugging-guide.md`](docs/guides/debugging-guide.md)
> covers trace capture, the debugger UI, and case-by-case debugging workflows.
>
> **All-in-one test guide:** [`docs/guides/all-in-one-testing-guide.md`](docs/guides/all-in-one-testing-guide.md)
> contains the full test matrix and copy/paste acceptance checks.
>
> **Node unit testing:** [`docs/guides/unit-testing-nodes.md`](docs/guides/unit-testing-nodes.md)
> shows how to test one AI Node in isolation with `NodeTestHarness`.
>
> **Agentic tools and MCP:** [`docs/guides/agentic-tools.md`](docs/guides/agentic-tools.md)
> covers `ToolSpec`, LLM tool calling, `run_agent_loop`, MCP tool discovery and
> multi-server routing.
>
> **Skills and AGENTS.md:** [`docs/guides/skills-and-agents-md.md`](docs/guides/skills-and-agents-md.md)
> covers `SKILL.md` loading, hierarchical `AGENTS.md` and `NodeContext` instructions.
>
> **Process memory:** [`docs/guides/process-memory.md`](docs/guides/process-memory.md)
> covers shared memory across Flowable AI Nodes with in-memory/Postgres stores.

---

## 1. Repository layout

```text
ai-node-sdk/
  src/dw_sdk/               # SDK: contracts, errors, nodes, config, resources,
                            # llm, mcp, artifacts, execution, integrations,
                            # observability, evaluation, testing
  src/ai_node_service/      # reference service runtime and FastAPI app
  tests/
example/
  sample_dw/                # DW package: entry point, nodes, graphs, resources
  artifacts/inputs/         # sample input documents
  tests/
mockup-services/            # mock LLM/MCP + chat/email + external DB + KB/RAG
deploy/
  docker/                   # production-oriented Dockerfile + DB init
  flowable/processes/       # BPMN demo
  kubernetes/               # Deployment/Service/ConfigMap/Secret example
scripts/                    # invoke, event, Flowable demo scripts
tools/dw-debugger/          # standalone debug web app (not shipped with DW)
docs/                       # design documents + guides/runbook/ADRs
docker-compose.yml
```

The package entry point is `sample_dw.main:create_package`. It owns the explicit
`graph_id` → Graph builder mapping. There is **no central SDK Graph, Component or
Tool registry**; `ToolCatalog` is a package-local helper for LLM tool calling.

### 1.1 Implemented capabilities

| Area | Implemented |
|---|---|
| Node runtime | `BaseNode`, fresh `NodeContext`, validation, cancellation/deadline, LangGraph adapter |
| Durable execution | Postgres execution ledger, attempt IDs, atomic resume claims, event inbox, recovery/expiry |
| Suspension/resume | LangGraph checkpoints, event resume, Flowable-triggered resume, HITL |
| Integrations | OpenAI-compatible LLM, MCP tool gateway, artifacts, external DB tool calls, KB/RAG retrieval, Flowable 7.1 |
| Agentic tools | `ToolSpec`/`ToolCatalog`, LLM tool calling, bounded `run_agent_loop`, MCP `tools/list`, multi-server `MCPToolRouter` |
| Skills & instructions | `SKILL.md` loader/`SkillCatalog`, hierarchical `AGENTS.md`, `NodeContext.agent_instructions()` |
| Process memory | Flowable process-scoped `NodeContext.memory`, in-memory/Postgres stores, dedupe, retention, budgeted context |
| Observability | OpenTelemetry traces/metrics, structured safe logs, evaluation outbox |
| Evaluation | Offline runner, golden/error datasets, `AIJudge` structured scoring |
| Sample | 7 native LangGraph Graphs, 5 capability resource bundles, `AGENTS.md` + `product-advisor` skill, process-memory demo, chat/email/DB/KB scenarios |
| Debugging | Standalone DW Debugger: AI Node/graph trace, Graph state, Flowable activities/variables |
| Operations | Docker Compose, Kubernetes manifests, health/readiness, graceful shutdown, runbooks |

### 1.2 Sample scenarios

| Scenario | Graph | Demonstrates |
|---|---|---|
| Document review | `document-review` | LLM structured output, MCP policy tool, artifact read/write, HITL |
| Chat follow-up | `employee-followup` | Chat message, suspend, event-triggered resume |
| Email follow-up | `email-followup` | Email send, inbox reply, event resume |
| Product advisor | `product-advisor` | Classification, tool use, AI reasoning, AI-as-Judge, refinement loop, chat |
| Order support | `order-support` | External business DB, knowledge-base RAG, citations, chat answer |
| Process memory | `process-memory` | Shared fact between two Nodes through `NodeContext.memory` |
| Failure mapping | `failure-demo` | BusinessError vs TechnicalError mapping |

`product-advisor` and `order-support` use the mock chat to make agentic behavior
observable; `order-support` additionally uses the external DB and KB/RAG services.

---

## 2. Quick start with Docker

### 2.0 All-in-one stack

For a single command that starts **everything** (Postgres, all mocks, external DB,
knowledge base, AI Node Service, Flowable + worker and the debugger):

```bash
POSTGRES_PORT=55432 \
  docker compose -f docker-compose.all.yml up -d --build
```

This compose file has no profiles: the debugger and Flowable are always included,
and AI debug tracing is enabled (`capture_io=true`, token `debug-token`).

URLs:

```text
AI Node Service   http://localhost:8000
Mock chat/email   http://localhost:8003
External DB       http://localhost:8004
Knowledge base    http://localhost:8005
Flowable REST     http://localhost:8080/flowable-rest/service
DW Debugger       http://localhost:8100
```

Stop/reset:

```bash
docker compose -f docker-compose.all.yml down
docker compose -f docker-compose.all.yml down -v   # reset DB/artifacts
```

The profile-based `docker-compose.yml` remains available for lightweight runs
(DB + mocks only, `app`, `flowable`, `debug` profiles).

Full acceptance checklist:
[`docs/guides/all-in-one-testing-guide.md`](docs/guides/all-in-one-testing-guide.md).

### 2.1 Database + mocks + service

```bash
# If local Postgres already uses 5432:
POSTGRES_PORT=55432 \
  docker compose --profile app up -d --build \
  postgres mock-llm mock-mcp mock-workspace mock-business-db mock-knowledge ai-node-service
```

Check readiness:

```bash
curl -s http://localhost:8000/readyz
# {"ready":true,...,"checkpoint_backend":"postgres","store":true}
```

Invoke the document-review Graph (reads `file://inputs/contract.txt`):

```bash
uv run python scripts/invoke_sample.py \
  --url http://localhost:8000 \
  --document-id doc-1 \
  --execution-id exec-demo-1
```

Expected final envelope: `status=completed`, validated output, and a generated
`file://generated/...` report artifact.

### 2.2 Mock chat and email workspace

Open **<http://localhost:8003>**. The mock workspace has two tabs:

- **Chat** — mirrors outbound messages sent through the mock MCP
  `teams.send_message` tool. Replying in the UI signs and posts a
  `teams.message.received` event to the AI Node Service.
- **Email** — mirrors `email.send` tool calls. Replying posts an
  `email.reply.received` event.

End-to-end chat demo:

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"employee-followup",
    "execution_id":"exec-chat-ui-1",
    "input":{"employee_id":"emp-ui","message":"Please confirm your availability"}
  }'
```

The MCP mock mirrors the outbound chat message into <http://localhost:8003>.
Reply there; the UI reports the signed event delivery and the suspended Graph
resumes. The **Event deliveries** panel keeps failed deliveries and exposes a
retry that reuses the same `event_id` (deduplication-safe).

Email demo:

```bash
uv run python scripts/invoke_email_sample.py --execution-id exec-email-ui-1
```

Then open the **Email** tab and reply to the thread.

### 2.3 Agentic product advisor — reasoning + AI-as-Judge

`product-advisor` demonstrates a full agentic workflow using the mock chat:

```text
classify need
  -> catalog.search (MCP tool)
  -> reason/select product
  -> AI judge
       -> one optional refinement loop (max 1)
  -> send recommendation in mock chat
  -> durable suspend
  -> customer replies with the reason
  -> classify reason
  -> final AI judge
  -> validated output
```

Run:

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"product-advisor",
    "execution_id":"exec-advisor-1",
    "input":{
      "customer_id":"cust-1",
      "message":"I need an affordable laptop for work; budget matters",
      "budget":900
    }
  }'
```

Open <http://localhost:8003>, select the new Chat thread, and reply, for example:
`Budget matters most; I want the lowest price.`

The completed output contains:

- `need` — classification (intent, category, priorities);
- `selection` — chosen product, rationale and ranked candidates;
- `pre_judgement` — AI judge before contacting the customer;
- `refinement_attempts` — evidence of the bounded agentic loop;
- `reason_analysis` — reason classification from the chat reply;
- `final_judgement` — AI judge after the reason is known.

The reusable judge utility is `dw_sdk.evaluation.AIJudge` (structured
`JudgeVerdict` with score/pass/rationale/risks). It can be used in an explicit
Graph node or offline evaluation.

### 2.4 External DB + Knowledge Base RAG

Two mock services simulate systems outside the DW runtime:

- **External business DB** — `http://localhost:8004` (customers, orders, inventory).
  Its data is unrelated to the DW execution ledger, checkpoints or Flowable DB.
- **Knowledge base / RAG** — `http://localhost:8005` (documents, chunks, search
  with citations). Retrieval is deterministic keyword scoring for local demos.

`order-support` combines them:

```text
db.customer.get + db.orders.list   (external DB facts)
  -> kb.search                     (retrieved chunks)
  -> LLM answer with citations     (RAG)
  -> send answer in mock chat
  -> validated output
```

Run:

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"order-support",
    "execution_id":"exec-order-support-1",
    "input":{
      "customer_id":"cust-1",
      "question":"Can I return my laptop and what warranty do I have?"
    }
  }'
```

The completion includes:

- `customer` and `orders` from the external DB;
- `answer`, `citations`, `confidence`, `facts_used`;
- `retrieved_chunks` with document/chunk citations.

The same answer is sent to the customer thread in the mock chat UI
(<http://localhost:8003>).

### 2.5 Event-driven suspension, durable resume

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"employee-followup",
    "execution_id":"exec-followup-1",
    "input":{"employee_id":"emp-1","message":"Please confirm your availability"}
  }'
```

The response contains `status=suspended` and a `suspensions[0].correlation_id`
(e.g. `thread-...`). Send the authenticated reply event:

```bash
uv run python scripts/send_event.py \
  --url http://localhost:8000 \
  --correlation-id thread-... \
  --text "Confirmed"
```

Durability proof: run the same flow, `docker compose restart ai-node-service`,
then send the event. The Graph resumes from the Postgres LangGraph checkpoint
with the same `execution_id` and a new `attempt_id`.

### 2.6 Human-in-the-loop

Invoke `document-review` with `"requires_human": true` and the high-risk artifact
`file://inputs/high-risk-contract.txt`. Send a `human.decision` event:

```json
{
  "event_id": "evt-1",
  "correlation_id": "review:exec-hitl-1",
  "event_type": "human.decision",
  "occurred_at": "2026-12-02T10:30:00Z",
  "payload": {"decision": "approved", "edited_summary": "Approved with edits"}
}
```

Use `scripts/send_event.py --event-type human.decision --secret ...` or adapt the
JSON body.

### 2.7 Flowable 7.1 BPMN demo (optional)

```bash
POSTGRES_PORT=55432 docker compose --profile flowable up -d flowable flowable-worker
uv run python scripts/flowable_demo.py
```

The script deploys `deploy/flowable/processes/dw-ai-demo.bpmn20.xml`, starts a
process, waits for the AI suspension, completes the BPMN human task with
`flowable_resume=true` / `resume_decision=approved`, and verifies that the second
External Task resumes the same logical execution.

Flowable REST defaults in this repo: `http://localhost:8080/flowable-rest/service`,
user `rest-admin`, password `test` (development only).

---

## 3. Local development (no Docker)

```bash
uv sync --all-packages
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests -q
uv run ruff check ai-node-sdk example mockup-services scripts
uv run mypy ai-node-sdk/src --ignore-missing-imports
# Postgres integration test (after `docker compose up -d postgres`):
# DW_TEST_POSTGRES_DSN=postgresql://dw:dw@127.0.0.1:55432/dw \
#   uv run pytest ai-node-sdk/tests/test_postgres_store.py -q

# terminal 1
uv run uvicorn mock_llm.app:app --port 8001
# terminal 2 — mock MCP mirrors outbound messages into the workspace
MOCK_WORKSPACE_URL=http://127.0.0.1:8003 \
MOCK_DB_URL=http://127.0.0.1:8004 \
MOCK_KB_URL=http://127.0.0.1:8005 \
uv run uvicorn mock_mcp.app:app --port 8002
# terminal 3 — mock chat/email workspace
DW_EVENT_SECRET=demo-event-secret \
AI_NODE_URL=http://127.0.0.1:8010 \
uv run uvicorn mock_workspace.app:app --port 8003

# terminal 4 — external business DB
uv run uvicorn mock_business_db.app:app --port 8004

# terminal 5 — knowledge base
uv run uvicorn mock_knowledge.app:app --port 8005

# terminal 6 — AI Node Service
DW_LLM__BASE_URL=http://127.0.0.1:8001/v1 \
DW_MCP__BASE_URL=http://127.0.0.1:8002 \
DW_ARTIFACTS__BASE_DIR=$PWD/example/artifacts \
uv run ai-node-service serve \
  --config example/dw.yaml \
  --package sample_dw.main:create_package \
  --host 127.0.0.1 --port 8010
```

> The MCP mock reads `MOCK_WORKSPACE_URL` to mirror outbound chat/email messages
> into the workspace UI. Without it, tool calls still succeed but the UI does not
> show outbound messages.

Local defaults use the **in-memory** execution store and LangGraph checkpointer.
They are deliberately non-durable and are only for development/tests. Postgres is
required for replicas, restarts and the production posture.

Run a real Postgres locally:

```bash
POSTGRES_PORT=55432 docker compose up -d postgres
export DW_DATABASE__DSN=postgresql://dw:dw@127.0.0.1:55432/dw
export DW_CHECKPOINT__BACKEND=postgres
export DW_CHECKPOINT__DSN=$DW_DATABASE__DSN
```

---

## 4. HTTP interface

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz` | Liveness |
| `GET` | `/readyz` | Readiness + store reachability |
| `GET` | `/v1/package` | Package id/version/graphs/capabilities |
| `POST` | `/v1/invocations` | Start a Graph (`GraphInvocation`); `?mode=async` for durable async start |
| `POST` | `/v1/invocations/{execution_id}/resume` | Flowable/API resume (`ResumeRequest`) |
| `POST` | `/v1/events` | Authenticated external event ingress (HMAC) |
| `GET` | `/v1/executions` | List execution metadata (no business payload by default) |
| `GET` | `/v1/executions/{id}` | Execution metadata/status |
| `POST` | `/v1/executions/{id}/cancel` | Explicit cancellation |

Mock services:

| Service | URL | Useful endpoints |
|---|---|---|
| Mock workspace | `http://localhost:8003` | `/` UI, `/api/chat/*`, `/api/email/*`, `/api/deliveries` |
| External DB | `http://localhost:8004` | `/api/customers/{id}`, `/api/customers/{id}/orders`, `/api/inventory/query` |
| Knowledge base | `http://localhost:8005` | `/api/documents`, `/api/search?q=...` |
| Mock MCP | `http://localhost:8002` | `/v1/tools/{tool}/invoke`, `/healthz` |

Event signature: HMAC-SHA256 of the raw body, header `x-dw-signature` with either
`sha256=<hex>` or bare hex. Configure `DW_EVENTS__SECRET`. Insecure mode exists
only for local development (`DW_EVENTS__INSECURE_DEV_MODE=true`).

### API authentication and limits

API auth is disabled by default for local development. Enable service-token auth:

```yaml
api:
  auth_mode: token
  token: ${DW_API_TOKEN}
  scopes: [invoke, resume, cancel, read]
  max_body_bytes: 1048576
  rate_limit_per_minute: 60
```

Requests use `x-api-token`. Scopes are enforced per action:
`invoke`, `resume`, `cancel`, `read`. `POST /v1/events` continues to use HMAC and
does not use the API token. For production, put OAuth2/mTLS at the platform
gateway and forward a service token to the service.

Debugger calls can use `AI_API_TOKEN` when API auth is enabled.

### Async invocation

`POST /v1/invocations?mode=async` (or `Prefer: respond-async`) validates the
Graph input, persists the execution and a durable queue entry, then returns:

```json
{
  "status": "accepted",
  "execution_id": "exec-...",
  "graph_id": "document-review",
  "current_status": "PENDING",
  "status_url": "/v1/executions/exec-..."
}
```

An async worker claims the queue atomically, runs the Graph, and retries
transient failures with backoff. Poll `GET /v1/executions/{execution_id}` for
the terminal/suspended result. Settings:
`DW_RUNTIME__ASYNC_INVOCATION_ENABLED`,
`DW_RUNTIME__ASYNC_INVOCATION_MAX_ATTEMPTS`,
`DW_RUNTIME__ASYNC_INVOCATION_POLL_SECONDS`,
`DW_RUNTIME__ASYNC_INVOCATION_LEASE_SECONDS`,
`DW_RUNTIME__ASYNC_INVOCATION_RETRY_BACKOFF_SECONDS`,
`DW_RUNTIME__ASYNC_INVOCATION_RETRY_BACKOFF_MAX_SECONDS`.

Set `metadata.webhook_url` to receive a callback. Webhooks require
`DW_RUNTIME__ASYNC_WEBHOOK_ENABLED=true` and a matching
`DW_RUNTIME__ASYNC_WEBHOOK_ALLOWLIST` prefix; delivery goes through the durable
outbox with timeout and bounded retries. Delivery is at-least-once; use
`execution_id` (sent as `x-dw-idempotency-key`) for deduplication.

### Event retry and replay

- Events use `next_attempt_at`, exponential backoff, a grace window and a
  quarantine reason. Configure:
  `DW_RUNTIME__EVENT_GRACE_SECONDS`,
  `DW_RUNTIME__EVENT_RETRY_BACKOFF_SECONDS`,
  `DW_RUNTIME__EVENT_RETRY_BACKOFF_MAX_SECONDS`.
- Set `DW_RUNTIME__OUTPUT_REPLAY_MODE=ledger` to retain final output for safe
  terminal replay after an ambiguous Flowable ACK. This is business data; use
  only where retention policy permits.
- Recovery reconciliation fails waiting executions whose checkpoint is missing
  (`CHECKPOINT_MISSING`). Orphan checkpoint cleanup is opt-in:
  `DW_RUNTIME__ORPHAN_CHECKPOINT_CLEANUP_ENABLED=true` with
  `DW_RUNTIME__ORPHAN_CHECKPOINT_RETENTION_SECONDS` (default 86400). It only
  deletes checkpoints with no ledger record, past retention; the ledger is
  re-checked immediately before deletion.
- Retention pruning covers event inbox, evaluation outbox and terminal executions:
  `DW_EVENTS__RETENTION_DAYS`, `DW_EVALUATION__RETENTION_DAYS`,
  `DW_RUNTIME__EXECUTION_RETENTION_DAYS`.
- Event payloads can be encrypted at rest with a Fernet key:
  `DW_EVENTS__PAYLOAD_ENCRYPTION_KEY`. Rotation uses
  `DW_EVENTS__PREVIOUS_SECRETS` (list of previous HMAC secrets).
- Retry after a partial Graph is fail-fast by default. Explicit restart:
  `DW_RUNTIME__RETRY_MODE=restart` deletes the checkpoint thread and starts the
  Graph from input; use only with idempotent side effects.
- Execution transitions are enforced by the store; terminal states cannot be
  mutated, and `FAILED -> RUNNING` is allowed only through the explicit retry
  policy (`runtime.retry_mode`).
- `NodeContext.scoped_correlation_id(external_id)` namespaces an external
  thread/subject id by execution. The sample Nodes pass `correlation_namespace`
  to the mock MCP/workspace, which stores and returns the scoped value on reply.
- Release images are supply-chain pinned: Docker base images and external Compose
  images use `@sha256:` digests, and the runtime image installs from the frozen
  `uv.lock` via `uv sync --frozen`.
- Structured LLM output defaults to `json_object`; set
  `DW_LLM__STRUCTURED_MODE=json_schema` to send a JSON Schema to compatible
  providers.
- Artifact reads/writes use `DW_ARTIFACTS__PROVIDER=local|http`. The HTTP
  provider works with a generic object-store gateway or S3-compatible presigned
  URLs; configure `DW_ARTIFACTS__HTTP_BASE_URL`,
  `DW_ARTIFACTS__HTTP_TOKEN` and `DW_ARTIFACTS__ALLOWED_URI_PREFIXES`.
- MCP uses `DW_MCP__TRANSPORT=platform_http|mcp_streamable_http`. The streamable
  transport performs MCP `initialize`, keeps `Mcp-Session-Id`, parses JSON/SSE
  responses and only calls declared tools.
- Debug traces now include LLM (`llm.generate.*`) and MCP (`mcp.tool.*`) child
  spans; `DW_DEBUG__RETENTION_DAYS` prunes old trace events.
- Nodes can opt into `NodeRetryPolicy` for transient technical errors and attach
  `NodeHooks` (before/after/error) through `GraphServices.node_hooks`.
- The mock knowledge base uses deterministic hash-vector + lexical hybrid
  retrieval; it is still a demo, not a production embedding database.
- Current release: `2.0.1`. SBOM and Trivy SARIF scans run in the supply-chain
  workflow; see `docs/RELEASE.md` for the release checklist.
- Standalone tools support optional tokens: `DEBUGGER_API_TOKEN` for the debugger
  and `WORKSPACE_API_TOKEN` for the mock workspace UI/API.
- `ai-node-service eval-compare --baseline old.json --candidate new.json` fails
  on regressions and reports pass-rate deltas.
- `GET /metrics` exposes in-process Prometheus-compatible HTTP and PostgreSQL
  query metrics. W3C `traceparent` is extracted from incoming HTTP requests.
  Alert rules and a Grafana dashboard are in `deploy/observability/`.
- Database migrations are ordered and additive (`dw_schema_migrations`).
  Set `DW_DATABASE__SCHEMA_NAME` to isolate all service tables in a non-public
  schema; pool sizes/timeouts are configurable under `DW_DATABASE__*`.
- LangGraph checkpoints use a reconnecting psycopg pool, so a short PostgreSQL
  restart does not permanently break readiness.
- Multi-replica/load/restart/duplicate-event smoke:
  `uv run python scripts/chaos_all_in_one.py --concurrency 12` (stack must be up).
- Two-replica HA, pod-kill and DB-restart smoke:
  `docker compose -f docker-compose.all.yml -f docker-compose.ha.yml up -d --build`
  then `uv run python scripts/ha_smoke.py`. The `ha-smoke` CI job runs this on push.

CLI:

```bash
uv run ai-node-service --help
uv run ai-node-service serve ...
uv run ai-node-service flowable-worker ...
uv run ai-node-service check-config --config example/dw.yaml
uv run ai-node-service eval --dataset example/tests/datasets/failure_demo.jsonl \
  --graph failure-demo --config example/dw.yaml

uv run ai-node-service eval-compare \
  --baseline baseline.json --candidate candidate.json
```

---

## 4.1 DW Debugger (standalone tool)

`tools/dw-debugger/` is intentionally outside the DW package/runtime and is not
included in the AI Node Service image. It helps answer:

- Where is the execution now, and how many attempts has it had?
- Which AI Node ran, with what input/output, duration and error?
- What does the LangGraph checkpoint state look like?
- Which Flowable activities/tasks/variables occurred for the same business key?
- Where did an event resume or a node fail?

Tracing is disabled by default. To enable debug capture:

```bash
DW_DEBUG_ENABLED=true \
DW_DEBUG_CAPTURE_IO=true \
DW_DEBUG_API_TOKEN=debug-token \
  docker compose --profile app --profile debug up -d --build --force-recreate \
  ai-node-service dw-debugger
```

Open **<http://localhost:8100>** and enter an AI `execution_id`, Flowable
`process_instance_id`, or `businessKey`.

AI Node Service debug endpoints (token protected):

- `GET /v1/debug/executions/{id}/trace`
- `GET /v1/debug/executions/{id}/state`
- `GET /v1/debug/executions`

Trace events are written to `dw_trace_events` only when
`DW_DEBUG__ENABLED=true`. `DW_DEBUG__CAPTURE_IO=true` stores node/graph input and
output (secrets redacted, payload bounded by `DW_DEBUG__MAX_PAYLOAD_CHARS`).
Use this tool only on trusted networks.

See [`docs/guides/debugging-guide.md`](docs/guides/debugging-guide.md),
[`tools/dw-debugger/README.md`](tools/dw-debugger/README.md) and
[`docs/guides/run-guide.md`](docs/guides/run-guide.md).

---

## 5. Authoring a DW package

### 5.0 Scaffolding

For a new DW:

```bash
uvx create-dw my-dw
```

The scaffold lives in `tools/create-dw`, currently released as `2.0.1`
(`create-dw-v2.0.1`). It creates an independent project that depends on published
`ai-dw-sdk`, with optional Docker, CI, tests, lint, pre-commit, VS Code, devcontainer
and local SDK support. See `tools/create-dw/README.md`.

For an unpublished or monorepo-fixed SDK, generate a self-contained project with
vendored SDK source:

```bash
create-dw my-dw --sdk-mode vendored --sdk-path ../DW-AI-NODE-SDK
```

Vendored mode removes the `ai-dw-sdk` dependency, copies `dw_sdk` and
`ai_node_service`, and adds `VENDORED_SDK.md` plus
`scripts/update-vendored-sdk.sh`. It is an explicit fixed-snapshot choice, not the
default; update it manually and review the diff.


### 5.1 Package entry point

A DW declares its SDK compatibility:

```python
DWPackage(
    package_id="my-dw",
    version="2.0.1",
    api_version="dw-sdk/v1",
    requires_sdk=">=2.0,<3.0",
    ...
)
```

The SDK rejects an unsupported `api_version` or an installed SDK outside
`requires_sdk`. The golden compatibility test is
`example/tests/test_sdk_compatibility.py`. Start a new DW from
[`docs/guides/dw-starter.md`](docs/guides/dw-starter.md).


```python
from pathlib import Path
from dw_sdk.package import DWPackage, GraphSpec
from dw_sdk.resources.manifest import PackageResourceResolver

def create_package() -> DWPackage:
    resolver = PackageResourceResolver(Path(__file__).parent / "resources")
    resolver.load_all()
    return DWPackage(
        package_id="my-dw",
        version="2.0.1",
        api_version="dw-sdk/v1",
        requires_sdk=">=2.0,<3.0",
        graphs={
            "my-graph": GraphSpec(
                graph_id="my-graph",
                builder=build_my_graph,            # (services, checkpointer) -> compiled graph
                input_model=MyInput,
                output_model=MyOutput,
            )
        },
        resources=resolver,
    )
```

The service compiles each Graph with the shared durable LangGraph checkpointer.

### 5.2 Nodes

```python
class ClassifyNode(BaseNode[ClassifyInput, ClassifyOutput]):
    node_id = "classify"
    input_schema = ClassifyInput
    output_schema = ClassifyOutput

    async def execute(self, input, context: NodeContext) -> ClassifyOutput:
        context.check_active()                    # cancellation + deadline
        prompt = context.resources.get_text("my-capability", "prompts/system", "1.0")
        result = await context.llm.generate_structured(prompt, ClassifyOutput)
        return result.value
```

Rules enforced/practised by the SDK:

- one lightweight `BaseNode`; no mandatory Component base class or registry;
- `NodeContext` is created fresh per Node execution;
- Node instances may be reused but must not hold execution-specific mutable state;
- input/output validation produces normalized `VALIDATION_ERROR`s;
- shared LLM/HTTP clients must be concurrency-safe.

Use `dw_sdk.integrations.langgraph.as_langgraph_node(...)` or native LangGraph
node functions with `scope_from_config(config).context_for(node)`. The sample
uses both styles.

### 5.3 Resources

`resources/<capability>/manifest.yaml` declares Prompt (including instruction
text), Template, Schema, Sample and Skill resources with explicit immutable
versions and a required `sha256` content hash. Instruction-style prompts use
the `prompts/instructions/<name>` namespace. Resolution precedence is runtime override → package
resource → declared default (the sample always pins an explicit version).
Missing resources/versions, hash mismatches and invalid JSON Schemas raise
`RESOURCE_ERROR`; paths cannot escape the capability directory; cross-DW
resolution is impossible because each deployment loads one package.

After changing resource content, refresh manifest checksums:

```bash
uv run ai-node-service resources check --path example/sample_dw/resources
uv run ai-node-service resources sync --path example/sample_dw/resources
```

`check` is suitable for CI/hooks (non-zero on mismatch); `sync` preserves
manifest comments/formatting and updates `sha256` only. Bump `version` manually.
Projects generated by `create-dw` install a pre-commit resource checksum guard
when git is available.

Graphs can pin JSON Schema resources:

```python
GraphSpec(
    graph_id="document-review",
    builder=build_document_review,
    output_schema_resource=ResourceRef(
        "document-review", "schemas/review_output", "1.0"
    ),
)
```

The schema is validated after Pydantic input/output validation.

Runtime overrides:

```yaml
runtime:
  resource_overrides:
    document-review/prompts/system: |
      Override only the declared content; the type/version contract is unchanged.
```

### 5.4 Configuration

One loader owns precedence: **runtime override → environment → config files →
defaults**. Module-owned Pydantic schemas live in `dw_sdk.config.schemas`; the
service composes `AppSettings`.

- Environment: `DW_LLM__BASE_URL`, `DW_RUNTIME__GLOBAL_CONCURRENCY`, etc.
- Secrets: `${ENV_VAR}` references or env injection; fields use `SecretStr` and
  are masked in dumps/logs.
- Safe defaults: `llm.enabled` and `mcp.enabled` are `false`, with empty
  endpoint/model defaults. Enable them explicitly and provide real endpoints;
  the service rejects enabled integrations without the required configuration.
- Hot reload is intentionally not implemented.

---

## 6. Reliability semantics

- `execution_id` is stable for the logical Graph lifetime. Every start/resume gets
  a new `attempt_id`.
- Before acknowledging `SUSPENDED`, the service commits LangGraph's checkpoint,
  execution waiting state, correlations and expiry metadata. If the metadata
  commit fails, the attempt is reported as a technical failure rather than a
  successful suspension.
- Resume claims are atomic (`SELECT … FOR UPDATE` + compare-and-set in Postgres).
  Only one event/Flowable trigger can start a resume attempt.
- Events are written to a durable inbox **before** HTTP acknowledgement,
  deduplicated by `event_id`, then correlated and dispatched. A recovery loop
  scans accepted-but-undispatched events, expires waiting executions and reaps
  stale attempt leases.
- No worker lock is held while suspended. Flowable tasks are completed with a
  suspension acknowledgement; a later External Task can resume the execution.
- Delivery is at-least-once. There is no exactly-once claim. Side effects should
  use idempotency keys (sample MCP calls use `execution_id:operation`).
- Incompatible package deployments fail safely with `PACKAGE_INCOMPATIBLE`
  instead of silently restoring stale Graph state. Operators must drain, migrate
  or expire suspended executions.
- Business errors are never retried as technical failures by default.

---

## 7. Observability and evaluation

- OpenTelemetry traces cover Flowable task → service attempt → Graph → Node →
  LLM/MCP. Enable with `DW_TELEMETRY__ENABLED=true` and
  `DW_TELEMETRY__OTLP_ENDPOINT=...`.
- Raw prompts/responses/business payloads are not recorded by default. Attribute
  allowlisting and redaction drop sensitive keys. Content capture requires an
  explicit configuration decision.
- Offline evaluation: `ai-node-service eval` or
  `dw_sdk.evaluation.runner.run_graph_cases` with golden JSONL datasets.
- Production evaluation events are sampled, written to a durable outbox and
  published asynchronously. An evaluation outage cannot change a Graph result.

---

## 8. Known MVP limitations and decisions

See [`docs/TECH_DEBT.md`](docs/TECH_DEBT.md) for the prioritized technical debt
register, [`docs/adr/0001-mvp-decisions.md`](docs/adr/0001-mvp-decisions.md) and
[`docs/operations/runbook.md`](docs/operations/runbook.md).

- Flowable version targeted by the adapter/container: **7.1.0**. Flowable 7.1
  exposes the External Worker **Job** REST API (`/external-job-api/acquire/jobs`,
  `.../complete`, `.../bpmnError`, `.../fail`, `/unacquire/jobs`); the adapter
  defaults to `flowable.protocol=external_job`. The legacy
  `external_task` protocol (`fetchAndLock`, `extendLock`, ...) is also implemented.
  The 7.1 job API has no lock-extension endpoint, so configure a lock duration
  longer than the attempt deadline.
- Postgres is the reference durable backend for both LangGraph checkpoints and
  the execution/correlation ledger; they remain separate stores/tables.
- The SDK's MCP adapter supports the internal platform contract
  (`POST /v1/tools/{name}/invoke`) and MCP Streamable HTTP JSON-RPC. It is not an
  MCP server and does not grant tool permissions.
- In-memory stores/checkpointers are for local/tests only.
- `GraphResult.artifacts` is populated by an optional per-Graph artifact
  extractor; output itself remains Graph-specific and validated.
- If audit requirements conflict with privacy, set
  `runtime.persist_final_output=true` to replay terminal output idempotently. The
  default keeps final business output out of the coordination ledger.
- Mock services are demo implementations with JSON-file durability for the mock
  workspace. `mock_knowledge` uses hash-vector + lexical hybrid retrieval, not a
  production vector database. See `docs/TECH_DEBT.md` (`TD-33`).
- Flowable 7.1 external jobs have no lock-extension endpoint; keep the lock
  duration above the attempt deadline.

## 9. Verification snapshot

- `245 passed, 23 skipped` with `pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests tools/create-dw/tests` (Postgres tests pass when `DW_TEST_POSTGRES_DSN` is set).
- Ruff: pass; mypy: pass.
- Docker smoke: Postgres checkpointer, mock LLM/MCP/workspace/DB/KB, AI Node Service.
- E2E verified: document review, HITL, chat resume, email resume, product advisor
  with AI judge, order support with DB + RAG, Flowable-triggered resume, and the
  standalone debugger reading AI trace/state + Flowable activity/variables.
- Postgres integration test passes when `DW_TEST_POSTGRES_DSN` is set.
- Debug trace is opt-in and local/debug-tool oriented. It includes LLM/MCP child
  spans, retention and optional `DEBUGGER_API_TOKEN`; see `TD-34` for the
  read-only Flowable boundary.
- Known gaps and upgrade backlog: [`docs/TECH_DEBT.md`](docs/TECH_DEBT.md).

---

## 10. License

Released under the [MIT License](LICENSE).

Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau).

Permission is granted to use, copy, modify, merge, publish, distribute,
sublicense and sell copies of this software, provided the copyright notice and
permission notice are included. The software is provided **as is**, without
warranty of any kind.
