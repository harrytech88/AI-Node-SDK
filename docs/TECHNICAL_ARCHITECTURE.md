# Technical Architecture — Digital Worker AI Node SDK

**Document ID:** DW-SDK-ARCH  
**Version:** 1.0  
**Status:** 1.0 architecture baseline<br>
**Date:** 2026-12-24
**Language:** English (technical reference)

## 1. Purpose and scope

This document defines the architecture for the Python Digital Worker AI Node SDK (`ai-dw-sdk`) and the AI Node Service that hosts a DW package. It is the architecture baseline for the 1.0 SRS.

The solution uses:

- **Flowable BPMN** for business-process orchestration.
- **LangGraph** for AI Graph orchestration, state, interrupts, and checkpointing.
- **DW SDK** for Node contracts and lifecycle, resources, LLM access, runtime utilities, and integrations.
- **AI Node Service** for hosting a single DW package, accepting executions and resume triggers, and connecting the SDK to platform infrastructure.
- **Platform services** for OpenAI-compatible LLM access, MCP tools, identity/secrets, event ingress, and artifact storage.
- **Kubernetes** for deployment, isolation, scaling, and operational lifecycle.

The SDK is an application framework, not another workflow engine. It does not replace Flowable, LangGraph, OpenTelemetry, MCP, or provider SDKs.

### 1.1 Design principles

1. Delegate business orchestration to Flowable and AI orchestration to LangGraph.
2. Keep the SDK small, async-first, and production-oriented.
3. Keep each DW package isolated; no multi-DW runtime or cross-DW resource sharing in MVP.
4. Use explicit contracts at service and platform boundaries.
5. Persist only the state required for reliable recovery; do not persist raw prompts, responses, or business payloads by default.
6. Prefer existing ecosystem capabilities over custom managers, registries, or engines.
7. Treat delivery as at-least-once where distributed systems make exactly-once guarantees impossible; use idempotency and reconciliation.

## 2. Normative terminology

These definitions must be used consistently throughout SDK code and documentation.

| Term | Definition | Examples |
|---|---|---|
| **Node** | An independently executable unit of AI or application logic. | Classification, reasoning, judging, transformation |
| **Component** | A reusable building block used inside a Node. It does not require a common base class. | Prompt builder, context builder, parser, validator |
| **Graph** | A workflow composed of Nodes and orchestrated by LangGraph. | Document review Graph, employee onboarding Graph |

An agentic workflow is normally represented as a Graph, not as a special mandatory Node subclass. Labels such as `reasoning`, `judge`, or `classification` are metadata/conventions, not a class hierarchy.

## 3. System context and responsibility boundaries

```text
Digital Worker Platform
├── Flowable BPMN
│   ├── business routing and process state
│   ├── timers, escalation and BPMN human tasks
│   └── External Worker protocol
├── Platform Services
│   ├── OpenAI-compatible LLM Gateway
│   ├── MCP services and tool permissions
│   ├── event ingress / webhook integration
│   ├── artifact/object storage
│   └── secrets and configuration
└── Kubernetes
    └── AI Node Service (one DW package per deployment)
        ├── DW package: Nodes, Python Graph definitions, resources, skills, AGENTS.md
        ├── DW SDK
        ├── LangGraph
        ├── process-scoped memory store (optional)
        └── persistent state / event-correlation integrations
```

| System | Owns |
|---|---|
| Flowable | Business workflow, routing, timers, escalation, BPMN human tasks, process variables and business-level retry |
| LangGraph | Graph topology and execution, Graph state, interrupt/resume semantics and checkpoint integration |
| DW SDK | Node contract/lifecycle, NodeContext, resource/skill/AGENTS.md loading, process-memory API/context rendering, LLM application API, shared components, error normalization and technical instrumentation |
| DW package | Business-specific Nodes, Python Graph definitions, capability manifests/resources, skills, AGENTS.md and package configuration |
| AI Node Service | Service lifecycle, Graph dispatch, execution identity/ledger integration, suspended-execution coordination, event correlation/resume dispatch and optional durable process-memory store |
| Platform | LLM Gateway, MCP servers and permissions, credentials, event ingress, artifact storage and deployment governance |
| OpenTelemetry ecosystem | Trace/metric/log transport and storage |
| Evaluation worker/service | Asynchronous production evaluation processing |

### 3.1 Explicit non-goals

The MVP will not implement a BPMN engine, a replacement Graph engine, a Graph Registry in the SDK, a Component Registry, a central Tool Registry, a custom memory/checkpoint engine, a multi-tenant runtime, cross-DW communication, an LLM billing/router gateway, a proprietary observability backend, a visual Graph editor, or a remote resource marketplace.

## 4. Package and deployment model

- One DW package maps to one logically isolated AI Node Service deployment.
- A deployment may have multiple Kubernetes replicas serving the same package and configuration.
- A service may execute multiple Graph executions concurrently, subject to bounded global and optional per-Graph concurrency limits.
- The service is stateless with respect to process memory: durable execution coordination and LangGraph checkpoints must survive Pod restart and be usable across replicas.
- Each package owns its code, configuration, and resources. It cannot import or resolve resources from another DW package.

Suggested package layout:

```text
dw-package/
├── dw.yaml
├── AGENTS.md
├── config/
│   └── runtime.yaml
├── nodes/
├── graphs/
│   ├── document_review.py
│   └── employee_followup.py
├── resources/
│   └── document-review/
│       ├── manifest.yaml
│       ├── prompts/
│       ├── templates/
│       ├── schemas/
│       ├── samples/
│       └── skills/
│           └── product-advisor/
│               └── SKILL.md
└── tests/
```

## 5. Graph definition, dispatch, and invocation

### 5.1 Graph definitions

- Developers define Graphs in Python using native LangGraph APIs.
- The SDK does not provide a Graph Registry or a YAML Graph DSL.
- The AI Node Service/package entry point owns a small explicit dispatch mapping from incoming `graph_id` values to Python Graph builders/compiled Graph objects. This application-level mapping is not an SDK registry.
- Flowable sends `graph_id` and `input` in the task variables/envelope.
- There is no independent Graph version registry or Graph version field in the invocation contract. The deployed DW package determines the implementation.

Because checkpoint compatibility across code deployments cannot be assumed, the MVP does not promise that a suspended Graph can be resumed after an incompatible package deployment. Deployment procedures must drain, migrate, or explicitly expire incompatible suspended executions; the service must fail safely rather than silently resume incompatible state.

### 5.2 Execution mapping

For a normal Flowable invocation, one External Task starts one Graph execution attempt. A single logical Graph execution may span multiple attempts when it is suspended and later resumed. Each resume attempt can be triggered by a new Flowable External Task or by an external event.

Flowable does not know or orchestrate the internal Nodes of a Graph. Graph execution and intermediate state remain internal to LangGraph.

## 6. Execution contracts

### 6.1 Standard request envelope

The service boundary uses JSON. Pydantic models define and validate the SDK-side contracts; individual Graphs define their business-specific input/output models.

```json
{
  "graph_id": "document-review",
  "execution_id": "exec-uuid",
  "input": {
    "document_id": "doc-123",
    "review_mode": "strict"
  },
  "artifacts": [
    {
      "uri": "s3://dw-artifacts/documents/contract.pdf",
      "content_type": "application/pdf",
      "size": 182044
    }
  ],
  "metadata": {
    "flowable_process_instance_id": "process-123",
    "flowable_task_id": "task-456"
  }
}
```

Contract rules:

- `graph_id` identifies a Python Graph entry point exposed by the DW package.
- `execution_id` is stable for the logical Graph execution, including suspend/resume cycles. It is created by the initiating caller or service and must be unique within the DW deployment.
- `input` contains Graph-specific business input and is validated against that Graph's Pydantic input schema when configured.
- `artifacts` carries references to large files or binary content; binary payloads must not be embedded in Flowable variables or ordinary execution JSON.
- `metadata` carries correlation/trace/business context, not arbitrary Graph state.
- The service may add internal `attempt_id`, `resume_mode`, and correlation metadata without changing the Graph's business schema.

### 6.2 Artifact reference

`ArtifactRef` contains at minimum `uri`; optional fields include `content_type`, `size`, checksum and non-sensitive metadata. The service validates that the caller is authorized to access the referenced object. URI schemes and storage credentials are deployment-specific. The SDK does not implement object storage itself.

### 6.3 Output contract

A completed Graph returns one final output only. Intermediate Node results and Graph state are not returned to Flowable.

```json
{
  "status": "completed",
  "execution_id": "exec-uuid",
  "output": {
    "score": 85,
    "approved": true,
    "issues": []
  },
  "artifacts": [],
  "metadata": {}
}
```

The `output` is Graph-specific and validated against its configured Pydantic output model. `artifacts` contains references to generated files. The envelope is serialized to JSON for Flowable or other callers.

### 6.4 Result states

A Graph invocation attempt can produce:

- `COMPLETED`: final Graph output is available.
- `SUSPENDED`: Graph has persisted a checkpoint and is waiting for a future trigger. This is a successful suspension outcome, not a technical failure.
- `BUSINESS_ERROR`: a declared business outcome that must be mapped according to the caller integration.
- `TECHNICAL_ERROR`: execution could not complete due to a technical/application failure.
- `CANCELLED`: execution was explicitly cancelled.

For Flowable, a suspended attempt completes its current External Task with a suspension acknowledgement so BPMN can continue to its wait, timer, escalation, or other path. A later resume may be invoked by Flowable using a new External Task. The exact BPMN variable mapping is configurable by the DW integration.

## 7. Long-running execution, suspension, and resume

### 7.1 Three interaction patterns

The architecture supports all of the following:

1. **Synchronous interaction:** call a tool/API and receive the response during the same Graph attempt.
2. **Asynchronous request-response:** submit a request, persist/suspend, then resume when the external operation completes through callback or polling.
3. **Event-driven suspension:** emit a message/command, persist/suspend, and resume only if/when a correlated event arrives. The event may never arrive; BPMN may independently time out or escalate.

Human-in-the-loop is also supported. A Graph may interrupt and wait for human approval, rejection, or edited input. Human interaction can be initiated and delivered by a platform UI or other authorized channel; it is not inherently a BPMN task.

### 7.2 Suspension semantics

- Suspension is a durable transition, not a sleeping coroutine or a worker held in memory.
- LangGraph owns Graph state, interrupt semantics, and checkpoint content through its checkpointer integration.
- The service persists execution coordination metadata and correlation records separately from the LangGraph checkpoint.
- Once checkpoint and suspension metadata are durably committed, the current worker attempt releases its resources and, for Flowable, completes the current External Task with a suspension acknowledgement.
- No External Task lock is held while waiting for an arbitrary external response or human action.
- The service must not treat a successful outbound message send as proof that a reply will arrive.

### 7.3 Dual resume model

Both resume paths are first-class MVP capabilities.

**Flowable-triggered resume**

1. Graph suspends and checkpoint is persisted.
2. Current External Task is completed with `SUSPENDED` outcome and execution reference.
3. Flowable manages business waiting, timers, escalation, or human tasks.
4. When BPMN decides to resume, it creates a new External Task carrying `execution_id`, `graph_id`, and resume input/event.
5. AI Node Service loads the checkpoint and resumes the same logical execution.

**Event-triggered resume**

1. Graph suspends after registering a correlation key or subscription.
2. An authorized event source sends a webhook/callback/platform event to the AI Node Service event ingress.
3. The service authenticates and validates the event, correlates it to the suspended execution, and atomically claims the resume transition.
4. The service resumes LangGraph from the checkpoint with the event payload.

The service must support both paths without requiring every event to pass through Flowable. A deployment may choose which resume mode is allowed for a given Graph or suspension point.

### 7.4 Event correlation contract

A correlation record is distinct from a LangGraph checkpoint. It minimally records:

- `execution_id`
- `correlation_id` (unique or suitably scoped)
- expected `event_type` or subscription key
- checkpoint/thread reference needed to resume
- status (`WAITING`, `CONSUMED`, `EXPIRED`, `CANCELLED`)
- creation/expiry timestamps
- optional source and non-sensitive routing metadata

Inbound event envelope:

```json
{
  "event_id": "event-uuid",
  "correlation_id": "teams-reply-123",
  "event_type": "teams.message.received",
  "occurred_at": "2026-12-02T10:30:00Z",
  "payload": {
    "text": "Approved",
    "sender_id": "user-456"
  }
}
```

The service must authenticate the event source, validate the event schema, reject expired/unknown correlations, deduplicate by event identity, and prevent concurrent resume of the same execution. Sensitive event payloads must be subject to configured retention and redaction policies.

### 7.5 Execution identity and lifecycle

- `execution_id` identifies one logical Graph execution across all suspension/resume cycles.
- `attempt_id` identifies one concrete start/resume attempt and changes on every attempt.
- Flowable `external_task_id` identifies one task delivery; it is not the logical execution ID.
- `correlation_id` associates an external event or response with a suspended execution.
- External thread/subject ids should be scoped per execution by the DW (`NodeContext.scoped_correlation_id`) unless the deployment can guarantee global uniqueness.
- `checkpoint/thread_id` is the LangGraph persistence identity and must be mapped consistently to `execution_id`.

Suggested lifecycle:

```text
PENDING -> RUNNING
RUNNING -> COMPLETED | FAILED | BUSINESS_ERROR | CANCELLED
RUNNING -> SUSPENDED_EXTERNAL | SUSPENDED_HUMAN
SUSPENDED_* -> RUNNING
SUSPENDED_* -> EXPIRED | CANCELLED
```

These are service-level execution states. They do not replace LangGraph state or introduce a new Graph engine.

### 7.6 Concurrency, idempotency, and race handling

- Resume acquisition must be atomic across service replicas.
- Duplicate events and duplicate Flowable deliveries must not cause concurrent execution of the same logical checkpoint.
- If both Flowable and an event attempt to resume the same execution, only one may claim the resume transition; the other receives an already-claimed/already-consumed result.
- Outbound side effects must use idempotency keys where supported. The SDK cannot guarantee exactly-once side effects against arbitrary external systems.
- A durable execution ledger/correlation store is required for production multi-replica operation; in-memory maps alone are insufficient.
- The specific database/transport technology is a deployment decision, but the adapter contract and transactional guarantees are MVP requirements.

### 7.7 Timeout, expiry, cancellation, and escalation

- Suspended executions support expiry metadata and explicit cancellation.
- A timeout may be handled by Flowable BPMN (timer/escalation) or by a service-level expiry policy, depending on the use case.
- Expiry does not automatically imply Graph resume. BPMN may choose an escalation path and leave the Graph suspended until cancellation/cleanup.
- If a timeout event should be passed into the Graph, it is delivered as a correlated resume event.
- The service must define cleanup/retention for expired checkpoints and correlation records without deleting state still referenced by an active process.

### 7.8 Async invocation

Long Graph attempts can be started without holding an HTTP connection:

```text
POST /v1/invocations?mode=async
```

The API persists the execution and a durable queue entry, then returns `202`.
An async worker claims the queue entry, runs the Graph and records completion.
Queue leases allow another replica to retry after a worker crash.

Optional webhook completion uses the durable outbox with an allowlist, timeout
and bounded retries. Delivery is at-least-once; `execution_id` is the
deduplication key.

## 8. Flowable External Worker integration

The Flowable adapter is optional and isolated from Core SDK modules.

### 8.1 Responsibilities

- Acquire External Tasks for configured topics.
- Map topic/task variables to `graph_id`, `execution_id`, input, artifacts, and metadata.
- Start a Graph or resume an existing logical execution.
- Renew task lock only while a concrete worker attempt is actively processing.
- Complete task for final success or durable suspension acknowledgement.
- Report technical failures using the deployed Flowable protocol's retry/lock mechanism.
- Raise BPMN business errors for declared business failures.
- Stop accepting tasks and shut down safely.

### 8.2 Flowable outcome mapping

| SDK/service outcome | Flowable adapter behavior |
|---|---|
| `COMPLETED` | Complete External Task with final output variables |
| `SUSPENDED_*` | Complete External Task with suspension acknowledgement and execution reference; BPMN owns subsequent wait/escalation decisions |
| `BUSINESS_ERROR` | Raise configured BPMN business error with stable error code and safe details |
| `TECHNICAL_ERROR` | Report External Task failure with retry metadata when retryable |
| `CANCELLED` | Complete/cancel according to the configured BPMN contract; never complete a task no longer owned |

The adapter must not decide business policy. It maps outcomes to the protocol supported by the deployed Flowable version.

### 8.3 Locking and shutdown

Lock renewal applies only while a worker is actively executing a task attempt. It is not used to keep a suspended Graph alive. On lock loss, the worker must stop or safely abandon work where possible and must not complete a task it no longer owns. Graceful shutdown stops acquisition, allows a configured drain period, and safely handles remaining attempts.

### 8.4 Delivery semantics

Assume at-least-once delivery and ambiguous completion acknowledgements. Use task IDs plus DW identity as task-attempt idempotency keys. Reconcile uncertain task completion before repeating side effects. Do not claim exactly-once Graph execution.

## 9. Node framework

The SDK exposes one lightweight `BaseNode` abstraction. Node developers implement business logic; the SDK wraps the lifecycle.

Illustrative contract:

```python
class BaseNode:
    async def execute(self, input: dict, context: NodeContext) -> dict:
        raise NotImplementedError
```

SDK-managed lifecycle:

1. Resolve Node metadata and configured dependencies.
2. Validate input when a schema is declared.
3. Create a fresh `NodeContext` for this Node execution.
4. Invoke `execute`.
5. Validate output when a schema is declared.
6. Record technical telemetry and normalize errors.
7. Return the Node result to LangGraph.

Node instances may be reused. Execution-specific mutable data must not be stored on shared Node instances or shared clients. Shared clients may be reused only when concurrency-safe.

The SDK may expose `sdk.as_langgraph(...)` as a convenience adapter, but developers may also use Nodes directly with native LangGraph APIs. The SDK must not hide LangGraph state semantics.

## 10. NodeContext and Components

`NodeContext` is created per Node execution. It provides scoped access to:

- resource resolver;
- `LLMService`;
- authorized tool/MCP access;
- logger, tracer, and metrics handles;
- immutable runtime configuration;
- execution metadata and cancellation/deadline context.

A Component is a reusable helper inside a Node. Components may be functions, lightweight classes, or third-party objects. There is no required `BaseComponent`, lifecycle framework, or Component Registry in MVP. Dependency injection or direct construction is sufficient.

## 11. Resource management

### 11.1 Ownership and organization

Resources are package-local and organized by business capability, not by file type alone. Each capability managed by the SDK has a `manifest.yaml`.

```text
resources/
└── document-review/
    ├── manifest.yaml
    ├── prompts/
    ├── templates/
    ├── schemas/
    └── samples/
```

### 11.2 Manifest and resource versioning

The manifest is the metadata contract. Resource identity, version, content hash, and schema are separate. Every resource declares a `sha256`; published resource versions are immutable, so a content change must update the hash and create a new version. GraphSpec may pin Schema resources for input/output validation. Versions are independent of the DW package version. Resource references should pin an explicit version; where an unpinned default is allowed, it must be explicit in the manifest rather than guessed by the resolver.

Example:

```yaml
apiVersion: dw-sdk/v1
kind: Capability
metadata:
  id: document-review
  description: Review and evaluate business documents
resources:
  prompts:
    system:
      path: prompts/system/v2.0.md
      sha256: "<64 lowercase hex characters>"
      version: "2.0"
    instructions:
      review:
        path: prompts/instructions/v1.2.md
        sha256: "<64 lowercase hex characters>"
        version: "1.2"
  schemas:
    output:
      path: schemas/output/v1.0.json
      sha256: "<64 lowercase hex characters>"
      version: "1.0"
```

MVP resource types: Prompt (including instruction text), Template, Schema, Sample and Skill. Evaluation datasets may live under `tests/` and need not be production capability resources.

### 11.3 Sources, resolution, and validation

MVP sources are package files, built-in defaults where explicitly declared, and runtime overrides. External/remote resource sources are future scope. Suggested precedence:

1. Runtime override
2. Package resource
3. Explicit built-in default

The resolver must not silently invent missing resources. It validates manifest paths, declared types, versions, and schema compatibility. Runtime override cannot change the declared resource contract/type. Metadata is validated at startup; immutable content may be cached by identity and version.

## 12. LLM abstraction

### 12.1 Responsibility split

```text
Node -> LLMService -> LLMProvider adapter -> OpenAI-compatible endpoint
```

- `LLMService` is the stable developer API: text generation, structured generation, streaming, response normalization, technical errors, and telemetry.
- `LLMProvider` adapts the provider protocol/client and endpoint-specific details.
- Provider configuration is loaded through the unified configuration layer.
- Initial transport uses the OpenAI Python SDK against an OpenAI-compatible API, including the Platform's custom Gateway.

MVP operations include text generation, structured output, streaming, normalized response metadata, and technical error handling. Tool orchestration belongs to LangGraph/tool integration, not a separate LLM tool registry.

### 12.2 Gateway responsibilities

The Platform Gateway owns model routing, billing, quotas, commercial token budgets, and provider-level governance. The SDK may record technical usage metadata returned by the provider (such as token counts and latency) for observability, but does not enforce billing or quotas.

### 12.3 Retry boundaries

- LLM request retry: `LLMService` for explicitly transient provider/network/rate-limit errors, with bounded attempts and backoff.
- Node retry: only when explicitly configured and side effects are safe.
- Graph retry: LangGraph/application policy.
- External Task retry: Flowable policy.

Avoid retry amplification. Errors carry retryability metadata only when it can be determined reliably.

## 13. Context, memory, and retrieval

LangGraph owns Graph state, checkpointing, and interrupt/resume. The SDK does not build a separate Graph State Manager or checkpoint engine. SDK Context Builder utilities may assemble prompts/context within a Node. Knowledge retrieval/vector storage and RAG orchestration use Platform services and existing LangChain/LangGraph capabilities where appropriate. A generic Retriever abstraction is not required for MVP.

### 13.1 Skills and AGENTS.md

- Skills are capability resources: manifest-declared `skills/<name>` entries under `resources/<capability>/skills/<name>/SKILL.md` with optional YAML frontmatter (`name`, `description`, `allowed-tools`, metadata), Markdown instructions, references/scripts and a content checksum.
- `PackageResourceResolver.get_skill()`/`list_skills()` resolve manifest-declared skills; `ResourceKind.SKILL` is a first-class resource kind.
- Legacy filesystem layouts (`skills/<name>/SKILL.md` and `.agents/skills/...`) remain supported as fallback; resource skills take precedence on duplicate names.
- `AGENTS.md` files are loaded hierarchically from package root to a target directory and rendered in broad-to-specific order. They are instruction hierarchy, not capability resources.
- `DWPackage` records loaded `SkillCatalog` and `AgentsInstructions` and exposes them through `NodeContext.skills`, `NodeContext.agents_md` and `NodeContext.agent_instructions()`.
- Skill/AGENTS files are package-local and filesystem-only. `allowed-tools` frontmatter is descriptive; actual tool execution still requires ToolCatalog/MCP allowlists.
- Skill and AGENTS.md fingerprints are included in `DWPackage.compute_compatibility_id()`.

### 13.2 Process-scoped AI memory

- Process memory is curated, durable AI context shared by multiple AI Nodes/Graph executions. It is separate from Flowable process variables, LangGraph Graph state/checkpoints and the execution ledger.
- `MemoryScope` is isolated by `package_id + scope_id`. Scope resolution order is explicit `memory_scope` → `flowable_process_instance_id` (prefixed `process:`) → `execution_id` (prefixed `execution:`).
- `MemoryEntry` stores text content, namespace, kind, tags, metadata, importance, provenance, dedupe key, timestamps and optional expiry.
- `MemoryService` (`NodeContext.memory`) provides scoped `load()`/`remember()`/`forget()`; context is filtered and bounded by `max_entries`/`max_context_chars` and reports truncation.
- Writes are idempotent through `key`/`dedupe_key` (with a deterministic fallback from execution/node/content on retries).
- Reference stores: in-memory for local/test; Postgres `dw_memory_entries` for shared durable execution. Memory is disabled by default; production rejects the in-memory backend. Retention pruning runs in the recovery worker.
- Memory content is not logged or traced by default. Semantic/vector retrieval and automatic LLM summarization are future adapters behind `MemoryStore`.

## 14. Tool and MCP integration

- The Platform owns MCP servers, tool catalog, credentials, and permissions.
- The DW package declares which platform-authorized tools it expects to use.
- The SDK provides thin client/access adapters, normalized tool errors, and tool-call tracing.
- LangGraph controls when/how tools are invoked in a Graph.
- The SDK must not discover or grant new permissions, expose server credentials to Nodes, or implement a central Tool Registry/MCP server.
- Long-running tool/API interactions use the suspension and resume capabilities in Section 7; synchronous tool calls remain ordinary Node operations.

## 15. Runtime and AI Node Service

The runtime is async-first and based on Python asyncio and LangGraph. It is not a workflow engine.

MVP runtime capabilities:

- service startup/shutdown and readiness;
- Graph dispatch from explicit package-owned `graph_id` mapping;
- bounded global concurrency and optional per-Graph limits;
- deadlines, timeouts, cancellation propagation, and graceful shutdown;
- per-attempt context propagation;
- persistent checkpoint integration and durable execution/correlation coordination;
- event ingress and two resume modes;
- connection pooling/reuse for safe shared clients;
- optional FastAPI integration for HTTP/event endpoints (the SDK does not require a built-in HTTP server).

Blocking synchronous code must be isolated from the event loop using a bounded executor when needed. A service must not create unbounded background asyncio tasks as a durability mechanism.

## 16. Error model

The public contract distinguishes business outcomes from technical failures.

### 16.1 Business errors

`BusinessError` represents a valid business outcome that should be handled by the caller's business process (for example, policy rejection or a business precondition not met). It contains:

- stable `code`;
- safe human-readable `message`;
- optional structured `details`;
- optional declared BPMN error code mapping.

The Flowable adapter maps it to a BPMN business error. A business rejection is not a technical retry by default.

### 16.2 Technical errors

Normalized categories:

| Code | Meaning | Default retry posture |
|---|---|---|
| `VALIDATION_ERROR` | Invalid request or schema mismatch | Permanent; no retry |
| `RESOURCE_ERROR` | Missing/invalid resource or manifest | Permanent; no retry |
| `LLM_ERROR` | LLM endpoint/provider failure | Depends on cause |
| `TOOL_ERROR` | External tool/API failure | Depends on cause/idempotency |
| `TIMEOUT_ERROR` | Configured deadline exceeded | Depends on operation safety |
| `EXECUTION_ERROR` | Unhandled Node/Graph application failure | No automatic retry by default |
| `CHECKPOINT_ERROR` | Checkpoint persist/load failure | Potentially transient |
| `CORRELATION_ERROR` | Event cannot be safely correlated | No automatic retry; quarantine/report |
| `CONCURRENCY_ERROR` | Execution already claimed or conflicting resume | Treat as duplicate/conflict, not retry loop |
| `CANCELLED` | Explicit cancellation | No retry |
| `INTERNAL_ERROR` | Unexpected SDK/runtime failure | Depends on cause; default conservative |

Errors expose safe code/message, retryability, and correlation identifiers. Stack traces and sensitive provider payloads remain in protected logs/traces, subject to redaction. Do not expose secrets or raw prompts in Flowable variables.

## 17. Observability

Use OpenTelemetry rather than a proprietary telemetry framework. Trace hierarchy should cover:

- Flowable External Task attempt;
- AI Node Service request/attempt;
- logical Graph execution and each resume attempt;
- Node execution;
- LLM request;
- tool/MCP call;
- checkpoint and event-correlation operations.

Recommended attributes include DW/package identifier, `graph_id`, `execution_id`, `attempt_id`, Flowable process/task IDs, correlation ID, Node ID, model/provider, error code, and suspension/resume mode. Avoid sensitive business payloads. Raw prompt/response capture is disabled by default and requires explicit opt-in, masking, access control, and retention policy.

Metrics include execution counts by outcome, Graph/Node duration, suspended-execution age/count, resume latency, duplicate-event count, LLM/tool latency and errors, retries, concurrency saturation, and worker lock-renewal failures.

## 18. Evaluation

### 18.1 Offline evaluation

Support Node and Graph tests, golden datasets, sample-based tests, structured-output validation, AI-as-Judge, regression runs, and comparisons across prompt/model/resource versions. A Typer-based CLI may provide `ai-dw-sdk eval run`.

### 18.2 Production evaluation

Production evaluation is asynchronous and outside the critical Graph path. The AI Node Service emits an evaluation event; a separate worker processes it. Sampling is configurable. Event publication must use a durable transport or outbox mechanism; a fire-and-forget background coroutine is not sufficient. Evaluation failures must not change the business execution result. Raw content remains disabled by default and follows data retention/masking controls.

## 19. Unified configuration

Use one configuration loading/validation mechanism with module-owned schemas.

Suggested sources and precedence:

1. Runtime override (only where explicitly supported)
2. Environment variables
3. Configuration files (`dw.yaml`, `config/runtime.yaml`)
4. Module defaults

Secrets/API keys are injected from Kubernetes Secrets or environment/secret providers; never commit plaintext credentials. Hot reload is not required for MVP; configuration changes require restart/redeployment unless a specific setting is explicitly designed for safe runtime override.

## 20. Security and operational requirements

- Enforce Platform-issued tool permissions; never broaden access in the SDK.
- Authenticate event ingress and validate event source, schema, size, and replay protection.
- Protect checkpoint, execution ledger, correlation records, and artifact references with least-privilege access.
- Validate artifact access; avoid public object URLs unless explicitly approved.
- Apply payload size limits, request deadlines, concurrency limits, and bounded retries.
- Redact secrets and sensitive data from logs/traces.
- Keep prompt/response/business-payload persistence disabled by default.
- Support health, readiness, graceful shutdown, and Kubernetes resource limits.
- Define retention/cleanup policies for checkpoints, event records, artifacts, and execution metadata.

## 21. Suggested logical SDK modules

```text
dw_sdk/
├── core/                 # BaseNode, NodeContext, contracts, exceptions
├── resources/            # manifests, loader, resolver, versioning
├── llm/                  # LLMService, provider interface, OpenAI-compatible adapter
├── components/           # prompt/context builders, parsers, validators
├── runtime/              # lifecycle, concurrency, timeout, cancellation
├── integrations/
│   ├── langgraph/        # Node adapter/helpers; no Graph engine
│   ├── flowable/         # External Worker adapter
│   ├── mcp/              # authorized tool access adapter
│   └── events/           # event envelope and integration contracts
├── execution/            # execution metadata/contracts; durable store adapter interfaces
├── observability/        # OpenTelemetry instrumentation
├── evaluation/           # datasets, runner, event contract
└── config/               # unified loader and schemas
```

These are logical boundaries, not a requirement to create large subsystems. The durable execution store and event transport are adapters to selected infrastructure, not proprietary engines.

## 22. Implementation sequence (completed for 1.0)

1. **Package/config/resources:** package conventions, Pydantic contracts, manifests, resolver and tests.
2. **Core/LLM/Graph:** BaseNode, NodeContext, Components, OpenAI-compatible LLMService, native LangGraph example.
3. **Execution runtime:** Graph dispatch, service lifecycle, bounded concurrency, errors, cancellation and output contracts.
4. **Persistence and suspension:** LangGraph checkpointer integration, execution ledger, correlation records, suspend/resume API, duplicate/race protection.
5. **Flowable and event integrations:** External Worker mapping, task lock handling, Flowable-triggered resume, authenticated event ingress and event-triggered resume.
6. **MCP and observability:** Platform-authorized tools, OpenTelemetry and privacy-safe instrumentation.
7. **Evaluation and hardening:** offline evaluation, durable production evaluation events, security/reliability tests and end-to-end examples.

## 23. Architecture Decision Records

| ID | Decision |
|---|---|
| ADR-001 | Flowable owns BPMN business orchestration; LangGraph owns AI Graph orchestration. |
| ADR-002 | Build a supporting Python DW SDK, not another workflow engine. |
| ADR-003 | Node, Component, and Graph have distinct normative meanings. |
| ADR-004 | One isolated AI Node Service deployment per DW package. |
| ADR-005 | Flowable integration uses External Worker protocol. |
| ADR-006 | One External Task starts one Graph attempt; a logical Graph execution may span multiple attempts through suspend/resume. |
| ADR-007 | Graphs are Python code using native LangGraph APIs; no SDK Graph Registry or separate Graph versioning. |
| ADR-008 | Flowable passes `graph_id` and input; package-owned dispatch maps IDs to Graph implementations. |
| ADR-009 | Pydantic validates contracts; JSON is the service/Flowable boundary format. |
| ADR-010 | Large data uses ArtifactRef/object storage; only final Graph output is returned, not intermediate state. |
| ADR-011 | Use one BaseNode abstraction; Node categories are metadata, not subclasses. |
| ADR-012 | NodeContext is per Node execution; safe clients may be shared at service scope. |
| ADR-013 | Components remain lightweight; no mandatory BaseComponent or registry. |
| ADR-014 | LLMService is provider-neutral; initial integration is OpenAI-compatible via OpenAI Python SDK. |
| ADR-015 | Gateway owns billing, quotas, token budgets, and model routing. |
| ADR-016 | Do not persist raw prompts/responses by default. |
| ADR-017 | LangGraph owns Graph state, checkpoints, interrupts, and resume semantics. |
| ADR-018 | Support synchronous, asynchronous request-response, and event-driven suspension, plus human-in-the-loop. |
| ADR-019 | Support both Flowable-triggered and event-triggered resume. |
| ADR-020 | AI Node Service owns event correlation and resume coordination; durable state is required across replicas/restarts. |
| ADR-021 | No worker lock is held while a Graph is suspended. |
| ADR-022 | Execution ID is stable across resumes; attempt ID and External Task ID are per-attempt. |
| ADR-023 | Platform owns MCP servers and permissions; SDK provides thin authorized access. |
| ADR-024 | OpenTelemetry is the observability standard. |
| ADR-025 | Offline and asynchronous production evaluation are supported. |
| ADR-026 | Capability resources are package-local, manifest-based, and independently versioned. |
| ADR-027 | Unified configuration uses module-owned schemas and explicit precedence. |
| ADR-028 | No multi-DW runtime, cross-DW resource sharing, Component Registry, or remote resource registry in MVP. |

## 24. Deployment-specific decisions

These remain deployment configuration choices, not SDK architecture changes:

1. Exact Flowable version/client and External Task protocol semantics.
2. Durable backend technology for LangGraph checkpoints and execution/correlation records.
3. Event transport/webhook ingress technology and delivery guarantees.
4. Artifact storage provider and URI scheme.
5. Concrete concurrency, timeout, retention, and shutdown limits.
6. Platform MCP credential/session contract and LLM Gateway extensions.
7. W3C trace-context propagation across Flowable and event boundaries.
8. Policy for draining or expiring suspended executions during incompatible DW package deployments.

## 25. Final position

The MVP is a Python SDK plus an AI Node Service runtime that lets a DW package define Nodes and native LangGraph Graphs, use platform-approved LLM/tools/resources, and execute reliably inside Kubernetes. Flowable remains the business-process engine. LangGraph remains the AI Graph and checkpoint engine. The SDK and service add the contracts, lifecycle, event correlation, integrations, and operational safeguards needed to make those systems work together.
