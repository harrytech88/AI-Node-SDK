# Software Requirements Specification — Digital Worker AI Node SDK

**Document ID:** DW-SDK-SRS  
**Version:** 1.0  
**Status:** 1.0 baseline (MVP scope)<br>
**Date:** 2026-12-24
**Related document:** `TECHNICAL_ARCHITECTURE.md`

## 1. Introduction

### 1.1 Purpose

This SRS defines the functional and non-functional requirements for the Python Digital Worker AI Node SDK (`ai-dw-sdk`) and its hosting AI Node Service runtime. It translates the agreed architecture into implementable and testable requirements for the 1.0 baseline.

### 1.2 Product scope

The product enables developers to build and operate AI capabilities inside isolated Digital Worker packages. A package contains Python Nodes, native LangGraph Graph definitions, capability resources, and configuration. Its AI Node Service executes Graphs, integrates with Flowable External Tasks and Platform services, and supports durable suspension/resume through external events or human interaction.

### 1.3 Out of scope

The MVP does not implement a BPMN engine, Graph engine, SDK Graph Registry, Component Registry, MCP server or permission system, LLM billing/router gateway, custom Graph-state/checkpoint engine, multi-tenant DW runtime, cross-DW communication, visual Graph editor, remote resource marketplace, or production evaluation dashboard. Process-scoped application memory for AI context is defined separately and does not replace Flowable process state or LangGraph checkpoints.

### 1.4 Normative terminology

- **Node:** independently executable unit of AI or application logic.
- **Component:** reusable building block used inside a Node.
- **Graph:** workflow composed of Nodes and orchestrated by LangGraph.
- **DW package:** isolated code/configuration/resource unit for one Digital Worker.
- **AI Node Service:** runtime deployment hosting one DW package.
- **Execution:** one logical Graph run, potentially spanning multiple attempts and suspension/resume cycles.
- **Attempt:** one concrete start or resume invocation of a Graph.
- **Suspension:** durable pause after a LangGraph checkpoint, releasing the current worker resources.
- **Prompt:** versioned model/instruction text under `resources/<capability>/prompts/`; prompt and instruction content share one resource type.
- **Skill:** package-local `SKILL.md` instruction bundle with optional references/scripts and tool metadata.
- **AGENTS.md:** package/repository-level instructions loaded hierarchically from root to a target directory.
- **Process memory:** curated, durable AI context shared by executions in a process/execution `MemoryScope`; not Graph state or BPMN process variables.

## 2. Overall description

### 2.1 Product perspective

The solution is composed of:

1. `ai-dw-sdk` Python library.
2. AI Node Service application/runtime built on the SDK.
3. DW package containing Nodes, Graphs, resources, and configuration.
4. Integrations with Flowable, LangGraph, OpenAI-compatible LLM Gateway, MCP Platform, artifact storage, event ingress, and OpenTelemetry.

### 2.2 User classes

| User class | Primary needs |
|---|---|
| DW Developer | Define Nodes/Graphs, use resources, LLM and tools, test locally |
| AI/Platform Engineer | Configure and deploy AI Node Service, persistence, secrets, scaling and observability |
| Business Process Developer | Invoke Graphs from Flowable, map outcomes, define waits/timeouts/escalations |
| Operations/SRE | Monitor health, execution state, errors, concurrency and suspended work |
| Evaluator/QA Engineer | Run offline tests and inspect asynchronous production evaluation results |

### 2.3 Operating environment

- Python async runtime.
- LangGraph for Graph execution and checkpointing.
- Pydantic for data contracts and validation.
- OpenAI Python SDK against an OpenAI-compatible endpoint.
- Kubernetes deployment.
- Flowable External Worker protocol/client selected for the target Flowable version.
- Platform-provided MCP and event integrations.
- OpenTelemetry instrumentation.

### 2.4 Design constraints

- One DW package per AI Node Service deployment.
- Multiple replicas may serve the same package.
- No cross-DW resource sharing.
- Graph definitions are Python code using native LangGraph APIs.
- SDK does not provide a Graph Registry or separate Graph versioning.
- Flowable invokes a Graph using `graph_id` and input.
- Graph returns only final output; intermediate results remain internal.

### 2.5 Assumptions and dependencies

- Platform provides an OpenAI-compatible LLM endpoint and credentials.
- Platform owns MCP server availability, tool permissions, and credentials.
- Deployment provides durable storage for LangGraph checkpoints and execution/correlation metadata.
- Deployment provides an authenticated event ingress mechanism for callback/platform events.
- Artifact/object storage is available for large input/output files.
- The exact Flowable version and its protocol capabilities are selected by the deployment team.

## 3. System context and high-level workflow

### 3.1 Normal execution

1. Flowable creates an External Task with `graph_id` and input.
2. AI Node Service acquires the task and creates or resolves `execution_id` and `attempt_id`.
3. Service resolves the package-owned Graph dispatch mapping.
4. LangGraph executes the Graph; Nodes use SDK NodeContext, resources, LLMService and authorized tools.
5. On completion, the service returns the final output and completes the External Task.
6. On BusinessError, the adapter raises a BPMN business error.
7. On retryable TechnicalError, the adapter reports External Task failure according to configured policy.

### 3.2 Suspension and resume

A Graph may send a message/command, start an asynchronous external operation, or request human input. It persists a LangGraph checkpoint, registers the required correlation metadata, and returns a durable `SUSPENDED` outcome. The current worker attempt releases its resources. Later, either Flowable or an authenticated event source triggers resume. The service atomically claims the resume, restores the checkpoint, supplies the new input/event, and starts a new attempt for the same logical execution.

## 4. Functional requirements

Priority notation: **MUST** = required for MVP; **SHOULD** = expected unless a documented reason exists; **MAY** = optional.

### 4.1 Package and Graph definition

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-GR-001 | The SDK MUST support DW package conventions for code, configuration, Graphs, Nodes, resources and tests. | MUST | A sample package loads with documented layout. |
| FR-GR-002 | Developers MUST define Graphs in Python using native LangGraph APIs. | MUST | A sample native LangGraph Graph runs in the service. |
| FR-GR-003 | The SDK MUST NOT require or expose a Graph Registry. | MUST | SDK public API has no mandatory registry; package entry point maps `graph_id` to Graph implementation. |
| FR-GR-004 | The service MUST accept `graph_id` and input for Graph invocation. | MUST | Unknown `graph_id` returns a normalized validation/not-found error without executing another Graph. |
| FR-GR-005 | The MVP MUST NOT introduce a separate Graph version registry or Graph version field. | MUST | Invocation contract contains no independent Graph version. |
| FR-GR-006 | The service MUST support multiple Graph definitions in one DW package. | MUST | Test package exposes and invokes at least two distinct Graphs. |
| FR-GR-007 | Flowable MUST NOT need to know internal Node topology. | MUST | Flowable contract contains Graph-level input/output only. |

### 4.2 Node framework and Components

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-ND-001 | SDK MUST provide one lightweight `BaseNode` contract with async `execute(input, context)`. | MUST | Custom Node can be implemented and executed in a LangGraph Graph. |
| FR-ND-002 | SDK MUST create a fresh `NodeContext` for every Node execution. | MUST | Concurrent test proves execution-specific context does not leak. |
| FR-ND-003 | SDK MUST support validation of Node input/output when schemas are configured. | MUST | Invalid input/output produces normalized validation error. |
| FR-ND-004 | Node instances MAY be reused, but execution-specific mutable state MUST NOT be stored on shared instances. | MUST | Concurrency test detects no cross-execution state contamination. |
| FR-ND-005 | SDK SHOULD provide an adapter/helper for using SDK Nodes in LangGraph. | SHOULD | Example uses helper; a second example uses native LangGraph integration. |
| FR-ND-006 | SDK MUST NOT impose a mandatory `BaseComponent` or Component Registry. | MUST | Plain function/class Component can be used inside a Node. |
| FR-ND-007 | SDK SHOULD include reusable prompt/context builder, parser and validator utilities. | SHOULD | Example Node composes at least two reusable Components. |

### 4.3 Input, output, and artifacts

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-IO-001 | Service boundaries MUST use JSON-serializable request/response envelopes. | MUST | Contract round-trips through JSON serialization. |
| FR-IO-002 | SDK MUST use Pydantic models to validate standard envelopes and Graph-specific schemas. | MUST | Valid and invalid schema test cases pass. |
| FR-IO-003 | Invocation MUST identify `graph_id`, `execution_id`, `input`, `artifacts`, and `metadata`. | MUST | Contract schema defines these fields; required/optional semantics documented. |
| FR-IO-004 | Graph-specific business input/output schemas MUST remain owned by each Graph/package. | MUST | Two Graphs can use different Pydantic models. |
| FR-IO-005 | Large/binary data MUST be passed by ArtifactRef/object-storage reference rather than embedded in Flowable variables. | MUST | Example reads an artifact via reference and returns a generated artifact reference. |
| FR-IO-006 | Artifact references MUST support at least URI and optional content type, size and metadata/checksum. | MUST | Schema validation and artifact authorization hook are tested. |
| FR-IO-007 | A completed Graph MUST return final output only; intermediate Node results/Graph state MUST NOT be exposed as Flowable output. | MUST | Integration test confirms only final output is mapped. |
| FR-IO-008 | The service MUST reject malformed envelopes, unsupported payloads, and unauthorized artifact access. | MUST | Negative tests return safe normalized errors. |

### 4.4 Error handling

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-ER-001 | SDK MUST distinguish BusinessError from TechnicalError. | MUST | Tests prove distinct types and adapter mappings. |
| FR-ER-002 | BusinessError MUST contain stable code, safe message, optional structured details and optional BPMN mapping. | MUST | Business error maps to configured BPMN error code. |
| FR-ER-003 | SDK MUST normalize at least validation, resource, LLM, tool, timeout, execution, checkpoint, correlation, concurrency, cancellation and internal errors. | MUST | Each category has a unit test and documented retry posture. |
| FR-ER-004 | Technical errors MUST expose retryability metadata only where determinable. | MUST | Transient and permanent error fixtures map differently. |
| FR-ER-005 | Error responses/logs MUST NOT expose secrets or raw sensitive payloads. | MUST | Redaction tests cover credentials and configured sensitive fields. |
| FR-ER-006 | Business errors MUST NOT be treated as technical retry by default. | MUST | Flowable adapter raises BPMN error rather than External Task retry. |
| FR-ER-007 | Retry policies MUST be bounded and separated across LLM request, Node, Graph and External Task layers. | MUST | Configuration/test demonstrates no unbounded retry amplification. |

### 4.5 LLM integration

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-LLM-001 | SDK MUST expose a provider-neutral `LLMService`. | MUST | Node uses same API against a configured OpenAI-compatible endpoint. |
| FR-LLM-002 | MVP provider integration MUST use the OpenAI Python SDK against an OpenAI-compatible API. | MUST | Integration test runs against mock OpenAI-compatible endpoint. |
| FR-LLM-003 | LLMService MUST support text generation and structured generation. | MUST | Tests validate plain text and Pydantic structured response. |
| FR-LLM-004 | LLMService SHOULD support streaming. | SHOULD | Streaming example consumes chunks asynchronously. |
| FR-LLM-005 | LLMService MUST normalize responses, technical errors and available usage metadata. | MUST | Provider response maps to SDK response model. |
| FR-LLM-006 | SDK MUST NOT implement billing, commercial quota, token budget enforcement or model routing. | MUST | No such policy engine is required in SDK; Gateway remains authoritative. |
| FR-LLM-007 | Raw prompts/responses MUST NOT be persisted by default. | MUST | Default telemetry contains metadata only. |

### 4.6 Resources and configuration

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-RS-001 | SDK MUST support capability-oriented package-local resources with `manifest.yaml`. | MUST | Sample capability manifest loads and validates. |
| FR-RS-002 | MVP resource types MUST include Prompt (including instruction text), Template, Schema, Sample and Skill. | MUST | Resolver loads each type in tests. |
| FR-RS-003 | Resource identity, version and content MUST be distinct; published versions MUST be immutable by convention/enforcement. | MUST | Updating content requires a new version reference. |
| FR-RS-004 | Resource versions MUST be independent of DW package version. | MUST | Test package pins resource versions independently. |
| FR-RS-005 | Resolver MUST support package resources and explicit runtime overrides. | MUST | Override takes precedence without modifying package content. |
| FR-RS-006 | Resolver MUST NOT silently invent missing resources or versions. | MUST | Missing resource/version produces RESOURCE_ERROR. |
| FR-RS-007 | Resource metadata MUST be validated at startup; immutable content MAY be cached by version. | MUST | Invalid manifest prevents readiness; valid content cache is tested. |
| FR-CF-001 | SDK MUST provide unified configuration loading with module-owned schemas. | MUST | One configuration bootstrap loads core and module settings. |
| FR-CF-002 | Precedence MUST be runtime override, environment, configuration files, then defaults. | MUST | Conflict test proves precedence. |
| FR-CF-003 | Secrets MUST be injected from environment/secret provider and MUST NOT be stored in plaintext package YAML. | MUST | Secret scan/test confirms sample package contains no credentials. |
| FR-CF-004 | Hot reload is not required for MVP. | MUST | Config change takes effect after restart/redeploy. |

### 4.7 Tool and MCP integration

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-MCP-001 | SDK MUST provide thin access to Platform-authorized MCP tools. | MUST | Node can call an explicitly permitted tool. |
| FR-MCP-002 | SDK MUST NOT grant permissions, expose server credentials, or implement a central Tool Registry. | MUST | Unauthorized tool call is rejected by integration boundary. |
| FR-MCP-003 | Tool errors MUST be normalized and tool calls traced. | MUST | Failure and success produce correlated telemetry. |
| FR-MCP-004 | LangGraph MUST remain responsible for tool-call orchestration within Graphs. | MUST | SDK does not impose an alternate agent loop. |

### 4.8 Execution runtime and service lifecycle

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-RT-001 | AI Node Service MUST support async Graph execution. | MUST | Concurrent async execution test passes. |
| FR-RT-002 | Service MUST enforce configurable bounded global concurrency and SHOULD support per-Graph limits. | MUST/SHOULD | Saturation test proves no unbounded task creation. |
| FR-RT-003 | Runtime MUST propagate deadlines, timeout and cancellation to supported operations. | MUST | Timeout/cancellation integration tests pass. |
| FR-RT-004 | Service MUST expose startup, readiness, liveness and graceful shutdown behavior. | MUST | Kubernetes-style lifecycle tests pass. |
| FR-RT-005 | Blocking synchronous operations MUST NOT block the event loop indefinitely. | MUST | Bounded executor or explicit rejection is tested. |
| FR-RT-006 | SDK MUST NOT implement its own workflow scheduler/engine. | MUST | Runtime delegates Graph control flow to LangGraph and business flow to Flowable. |

### 4.9 Long-running interaction, suspension and resume

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-LR-001 | The system MUST support synchronous external interactions. | MUST | Graph calls a mock API and continues in the same attempt. |
| FR-LR-002 | The system MUST support asynchronous request-response interactions using durable suspension and later resume. | MUST | Graph submits work, suspends, receives callback, and resumes. |
| FR-LR-003 | The system MUST support event-driven suspension where a response may never arrive. | MUST | Graph sends a message, suspends, and remains resumable without holding a worker. |
| FR-LR-004 | The system MUST support human-in-the-loop pause for approval, rejection or edited input. | MUST | Human event resumes the Graph with the supplied decision/data. |
| FR-LR-005 | LangGraph MUST own Graph state, interrupts and checkpoint semantics. | MUST | SDK uses LangGraph persistence/interrupt APIs and does not implement a custom checkpoint engine. |
| FR-LR-006 | Checkpoints MUST be durable across Pod restart and accessible to replicas. | MUST | Restart/replica test resumes an existing checkpoint. |
| FR-LR-007 | The service MUST persist execution coordination and event-correlation metadata separately from Graph checkpoint state. | MUST | Service can locate a checkpoint from execution/correlation identifiers. |
| FR-LR-008 | Suspension MUST release the active worker attempt; no Flowable lock or worker process is held while waiting. | MUST | Test verifies task completion/release and no active worker occupancy during wait. |
| FR-LR-009 | The system MUST support Flowable-triggered resume through a new External Task. | MUST | New task resumes the same logical execution with a new attempt ID. |
| FR-LR-010 | The system MUST support event-triggered resume directly through authenticated event ingress. | MUST | Callback resumes without requiring Flowable to mediate the event. |
| FR-LR-011 | Both resume paths MUST use the same logical `execution_id`; each attempt MUST have a distinct `attempt_id`. | MUST | Multi-resume test verifies stable execution ID and unique attempt IDs. |
| FR-LR-012 | Inbound event MUST include event identity, correlation identity, type and payload. | MUST | Valid event maps to one suspended execution. |
| FR-LR-013 | Event source MUST be authenticated and event schema validated. | MUST | Invalid signature/source/schema is rejected. |
| FR-LR-014 | Duplicate events MUST be deduplicated. | MUST | Replaying same event does not resume twice. |
| FR-LR-015 | Resume claiming MUST be atomic across replicas and across Flowable/event-triggered paths. | MUST | Race test proves only one resume attempt can claim an execution. |
| FR-LR-016 | Unknown, expired, cancelled or already-consumed correlations MUST be handled safely and observably. | MUST | Each case returns stable outcome and telemetry. |
| FR-LR-017 | Suspended executions MUST support expiry and explicit cancellation. | MUST | Expiry/cancel tests release or mark related records according to policy. |
| FR-LR-018 | Timeout/escalation MAY be owned by Flowable; expiry MUST NOT automatically resume a Graph unless configured. | MUST | BPMN timeout can escalate without Graph resume. |
| FR-LR-019 | If a timeout event is intended to continue the Graph, it MUST be delivered as a correlated resume event. | MUST | Timeout-resume test injects timeout payload. |
| FR-LR-020 | Outbound side effects SHOULD use idempotency keys where supported. | SHOULD | Example tool receives stable operation key across safe retries. |
| FR-LR-021 | The system MUST NOT claim exactly-once execution or side effects. | MUST | Documentation describes at-least-once delivery and duplicate protection. |
| FR-LR-022 | Resume across an incompatible DW package deployment MUST fail safely; transparent cross-version checkpoint migration is not required. | MUST | Compatibility mismatch prevents unsafe resume and emits actionable error. |

### 4.10 Flowable External Worker integration

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-FL-001 | Adapter MUST acquire tasks for configured topics using the selected Flowable External Worker protocol/client. | MUST | Integration test acquires a task from target Flowable. |
| FR-FL-002 | Adapter MUST map task variables to `graph_id`, `execution_id`, input, artifacts and metadata. | MUST | Mapping test covers valid and invalid task payloads. |
| FR-FL-003 | Adapter MUST map final Graph success to task completion and output variables. | MUST | Flowable receives expected final output. |
| FR-FL-004 | Adapter MUST map BusinessError to configured BPMN business error. | MUST | Boundary error path is triggered. |
| FR-FL-005 | Adapter MUST map retryable TechnicalError to External Task failure with bounded retry metadata. | MUST | Transient failure follows configured retry policy. |
| FR-FL-006 | Adapter MUST complete a task with a durable suspension acknowledgement when Graph suspends. | MUST | BPMN proceeds to wait/timer/escalation while Graph remains resumable. |
| FR-FL-007 | Adapter MUST support a new External Task to resume a suspended execution. | MUST | Resume task restores checkpoint and completes normally. |
| FR-FL-008 | Adapter MUST renew lock only during active task attempt and stop acting after lock ownership is lost. | MUST | Lock-expiry test prevents stale completion. |
| FR-FL-009 | Adapter MUST support graceful stop-acquisition and drain behavior. | MUST | Shutdown test safely handles active attempts. |
| FR-FL-010 | Adapter MUST handle ambiguous completion acknowledgement through idempotency/reconciliation. | MUST | Simulated lost response does not blindly repeat side effects. |

### 4.11 Event ingress and correlation

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-EV-001 | AI Node Service MUST expose an integration contract for receiving authorized external events. | MUST | Event endpoint/adapter accepts documented envelope. |
| FR-EV-002 | Service MUST correlate events to suspended executions using `correlation_id` and event type/subscription. | MUST | Event finds only the intended execution. |
| FR-EV-003 | Service MUST persist event receipt/deduplication state before acknowledging durable receipt. | MUST | Restart after acknowledgement does not lose accepted event. |
| FR-EV-004 | Service MUST prevent simultaneous resume from competing triggers. | MUST | Race test covers event and Flowable trigger. |
| FR-EV-005 | Event processing MUST be observable and failures quarantined/reported without corrupting checkpoint state. | MUST | Invalid event produces diagnostic state and does not alter Graph. |

### 4.12 Observability

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-OB-001 | SDK/service MUST use OpenTelemetry for traces and metrics. | MUST | Test exporter receives spans/metrics. |
| FR-OB-002 | Traces MUST correlate Flowable task, service attempt, logical execution, Graph, Node, LLM and tool operations. | MUST | End-to-end trace contains correlation attributes. |
| FR-OB-003 | Telemetry SHOULD include suspension age, resume latency, duplicate events, concurrency saturation and task lock failures. | SHOULD | Metrics are emitted in integration test. |
| FR-OB-004 | Raw prompts, responses and business payloads MUST NOT be recorded by default. | MUST | Default exporter contains metadata only. |
| FR-OB-005 | Configurable redaction/masking MUST be available for explicitly enabled content capture. | MUST | Sensitive fields are masked in test traces/logs. |

### 4.13 Evaluation

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-EVQ-001 | SDK MUST support offline Node and Graph tests. | MUST | pytest examples execute both. |
| FR-EVQ-002 | Offline evaluation MUST support sample/golden datasets and structured-output checks. | MUST | CLI/test runner evaluates a sample dataset. |
| FR-EVQ-003 | AI-as-Judge evaluation MAY be used in offline evaluation. | SHOULD | Example evaluator produces scored result. |
| FR-EVQ-004 | Production evaluation MUST run asynchronously outside the Graph critical path. | MUST | Evaluation outage does not change Graph outcome. |
| FR-EVQ-005 | Production evaluation events MUST use durable transport or outbox integration. | MUST | Restart test proves acknowledged events are not silently lost. |
| FR-EVQ-006 | Production evaluation MUST support sampling and privacy controls. | MUST | Sampling and payload masking are configurable. |

### 4.14 Skills and AGENTS.md

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|---|
| FR-SK-001 | SDK MUST load package-local skills from manifest-declared `resources/.../skills/` `SKILL.md` resources (with legacy filesystem fallback) and optional YAML frontmatter. | MUST | `ResourceKind.SKILL`/`get_skill()`/`load_skills()` load name, description, instructions, files, checksum and allowed-tools metadata. |
| FR-SK-002 | SDK MUST load `AGENTS.md` hierarchically from root to a target directory. | MUST | Root and nested AGENTS.md load in broad-to-specific order with scope. |
| FR-SK-003 | `DWPackage` MUST expose loaded skills and AGENTS.md through `NodeContext`. | MUST | `context.skills`, `context.agents_md` and `context.agent_instructions()` are available to Nodes. |
| FR-SK-004 | Skill and AGENTS.md content MUST be included in package compatibility fingerprints. | MUST | Changing skill/AGENTS.md content changes `compute_compatibility_id()`. |
| FR-SK-005 | Skill frontmatter `allowed-tools` MUST NOT grant tool execution permission by itself. | MUST | Tool calls still enforce ToolCatalog/MCP allowlist policy. |

### 4.15 Process-scoped memory

| ID | Requirement | Priority | Acceptance criteria |
|---|---|---|
| FR-MEM-001 | SDK MUST provide explicit memory entry/context APIs scoped by package and process/execution. | MUST | `NodeContext.memory.load()` and `remember()` work with `MemoryScope`. |
| FR-MEM-002 | Memory scope MUST resolve `memory_scope` → `flowable_process_instance_id` → `execution_id`. | MUST | Multiple executions in one Flowable process share memory; other processes are isolated. |
| FR-MEM-003 | Memory writes MUST support idempotent dedupe keys and source provenance. | MUST | Repeated writes with the same key upsert one entry. |
| FR-MEM-004 | Memory MUST support Postgres persistence and a local/test in-memory store. | MUST | Postgres conformance tests cover dedupe, scope isolation, filtering and retention. |
| FR-MEM-005 | Memory MUST be disabled by default and production must reject the in-memory backend. | MUST | `memory.enabled` defaults false; production startup fails for non-durable backend. |
| FR-MEM-006 | Memory context MUST be bounded by entry/character budgets and support expiry/retention cleanup. | MUST | Oversized writes are rejected; `MemoryContext.truncated` reflects budget cuts; recovery prunes retention. |
| FR-MEM-007 | Memory content MUST NOT be logged or traced by default. | MUST | Logs/traces contain metadata only. |

## 5. External interfaces

### 5.1 Flowable invocation envelope

Minimum logical request:

```json
{
  "graph_id": "document-review",
  "execution_id": "exec-uuid",
  "input": {"document_id": "doc-123"},
  "artifacts": [],
  "metadata": {
    "flowable_process_instance_id": "process-123",
    "flowable_task_id": "task-456"
  }
}
```

The actual transport fields are adapted to the selected Flowable version. The logical contract must remain stable.

### 5.2 Resume request

A resume request must identify the existing logical execution and provide the new data to inject into the Graph. The service must distinguish `resume_mode` (`flowable` or `event`) and assign a new attempt ID.

```json
{
  "execution_id": "exec-uuid",
  "graph_id": "employee-followup",
  "resume_mode": "flowable",
  "event": {
    "type": "approval.received",
    "payload": {"decision": "approved"}
  }
}
```

### 5.3 External event envelope

```json
{
  "event_id": "event-uuid",
  "correlation_id": "teams-thread-abc",
  "event_type": "teams.message.received",
  "occurred_at": "2026-12-02T10:30:00Z",
  "payload": {"text": "Approved"}
}
```

Event authentication/signature details are provided by the deployment's event ingress integration.

### 5.4 Final response envelope

```json
{
  "status": "completed",
  "execution_id": "exec-uuid",
  "output": {"approved": true},
  "artifacts": [],
  "metadata": {}
}
```

A suspension response contains `status: suspended`, `execution_id`, a safe correlation/reference handle, and no intermediate Graph state.

### 5.5 Error envelope

```json
{
  "status": "technical_error",
  "execution_id": "exec-uuid",
  "error": {
    "code": "LLM_ERROR",
    "message": "The model provider is temporarily unavailable.",
    "retryable": true,
    "details": {}
  }
}
```

Business errors use `status: business_error`, a stable business code, and optional BPMN mapping. Sensitive stack traces and provider payloads are excluded from public envelopes.

## 6. Non-functional requirements

| ID | Requirement | Priority | Verification |
|---|---|---|---|
| NFR-001 | Service MUST support multiple concurrent Graph executions with bounded memory/resource usage. | MUST | Load/concurrency test at configured limit. |
| NFR-002 | Service MUST support multiple replicas sharing durable checkpoint and coordination backends. | MUST | Cross-replica resume test. |
| NFR-003 | Accepted suspended executions and events MUST survive Pod restart. | MUST | Kill/restart test. |
| NFR-004 | Resume claiming and event deduplication MUST be atomic across replicas. | MUST | Race/duplicate test. |
| NFR-005 | Service MUST support graceful shutdown and Kubernetes health/readiness semantics. | MUST | Lifecycle integration test. |
| NFR-006 | All external calls MUST support configurable timeout/deadline where the underlying client allows it. | MUST | Timeout tests. |
| NFR-007 | Retries MUST be bounded, observable and classified by transient/permanent cause. | MUST | Retry policy tests. |
| NFR-008 | Secrets MUST be externalized and never logged. | MUST | Secret scanning and redaction tests. |
| NFR-009 | Raw prompt/response/business content MUST be disabled in logs/traces by default. | MUST | Default telemetry inspection. |
| NFR-010 | Artifact access MUST be authenticated/authorized and respect configured size limits. | MUST | Unauthorized/oversized artifact tests. |
| NFR-011 | Event ingress MUST authenticate sources and reject invalid/replayed events. | MUST | Signature and replay tests. |
| NFR-012 | Public error messages MUST be safe and stable; diagnostics remain in protected telemetry. | MUST | Error contract/security tests. |
| NFR-013 | SDK public API SHOULD remain small and avoid mandatory registries/managers for MVP. | SHOULD | API review. |
| NFR-014 | The package SHOULD be testable locally without requiring a live Flowable deployment. | SHOULD | Local Graph/SDK tests with fakes/mocks. |
| NFR-015 | Core modules SHOULD be independently unit-testable; integration adapters SHOULD be replaceable. | SHOULD | Test suite architecture review. |

No fixed throughput or latency SLA is specified in this SRS because deployment capacity, model endpoint, and infrastructure are not yet selected. Those values must be set during deployment sizing and load testing.

## 7. Data and persistence requirements

### 7.1 Data categories

| Data | Owner | Persistence requirement |
|---|---|---|
| Graph state/checkpoint | LangGraph checkpointer | Durable across restart/replicas |
| Execution ledger/status | AI Node Service integration | Durable, atomic transitions |
| Event correlation/subscription | AI Node Service integration | Durable, deduplicated, expiry-aware |
| Event inbox/deduplication | Event integration | Persist before durable acknowledgement |
| Artifacts | Platform object storage | External reference, access-controlled |
| Logs/traces/metrics | OpenTelemetry backend | Configured retention; content minimized |
| Evaluation events/results | Evaluation transport/worker | Durable asynchronous processing |
| Process memory entries | AI Node Service memory store | Scoped by package/process/execution; dedupe, expiry, retention; disabled by default |

### 7.2 Required execution metadata

At minimum, the service records identifiers and state transitions needed for reliable operation: DW/package identity, `graph_id`, `execution_id`, `attempt_id`, current status, checkpoint/thread reference, creation/update timestamps, resume mode, Flowable task/process IDs when applicable, correlation IDs, and safe error codes. Business payloads are not copied into the execution ledger by default.

### 7.3 Retention and cleanup

Retention periods are deployment-configured. Cleanup must not delete checkpoints or correlation records still referenced by active/suspended executions. Expiry, cancellation and terminal-state cleanup must be idempotent and observable.

## 8. Reliability and failure scenarios

The implementation MUST test at least these scenarios:

1. Graph completes successfully and Flowable receives final output.
2. Graph raises BusinessError and BPMN error boundary is triggered.
3. LLM/tool transient failure is retried only at the configured layer.
4. Worker crashes before task completion; task redelivery is reconciled.
5. Worker completes a task but loses the acknowledgement; no unsafe duplicate side effect is triggered.
6. Graph sends a Teams message, persists checkpoint and suspends; worker resources and task lock are released.
7. Teams reply arrives later and event-triggered resume continues the same execution.
8. No reply arrives; Flowable timer/escalation proceeds without requiring Graph resume.
9. Flowable creates a new External Task to resume the suspended Graph.
10. Human approval/rejection/edit resumes a Graph.
11. Duplicate event is delivered; Graph resumes once.
12. Two replicas race to resume the same execution; one wins atomically.
13. Pod restarts while an execution is suspended; a later event resumes it.
14. A timeout event resumes Graph only when explicitly configured; otherwise BPMN may escalate independently.
15. Incompatible package deployment does not silently resume stale checkpoint state.
16. Invalid/unauthorized event or artifact reference is rejected safely.
17. Graceful shutdown stops acquiring tasks and drains/abandons active work safely.
18. Evaluation transport outage does not affect business execution outcome.

## 9. Testing strategy and acceptance gates

### 9.1 Unit tests

Cover Pydantic contracts, Node lifecycle, NodeContext isolation, resource manifests/resolution, config precedence, LLM response/error normalization, error classification, event validation/deduplication, execution state transitions and idempotency keys.

### 9.2 Integration tests

Use mocks or test services for OpenAI-compatible LLM, MCP tools, checkpoint backend, execution/correlation store, artifact storage and event ingress. Test Flowable against the selected supported version before production rollout.

### 9.3 End-to-end sample

The MVP is not complete until a sample DW package demonstrates:

- at least two Python Nodes;
- at least two native LangGraph Graphs;
- Pydantic input/output contracts;
- capability manifest and versioned resources;
- LLM generation and structured output through OpenAI-compatible API;
- one authorized MCP tool call;
- large artifact reference;
- Flowable External Task start and final completion;
- BusinessError and TechnicalError mapping;
- asynchronous external interaction with checkpoint/suspend/resume;
- event-triggered resume;
- Flowable-triggered resume;
- HITL approval/rejection/edit;
- duplicate/racing event protection;
- Pod restart recovery;
- OpenTelemetry traces;
- offline evaluation and asynchronous production evaluation event.

### 9.4 MVP release acceptance

The MVP is accepted when all MUST requirements are implemented and tested, the end-to-end sample passes, operational runbooks cover deployment/restart/suspended execution cleanup, and all deployment-specific dependencies are documented. SHOULD requirements may be deferred only with a recorded rationale.

## 10. Implementation deliverables

1. Python package `ai-dw-sdk` with typed public APIs and documentation.
2. AI Node Service reference application with Graph dispatch, Flowable adapter and event ingress integration points.
3. Persistence adapters/contracts for LangGraph checkpointing and durable execution/correlation coordination.
4. OpenAI-compatible LLM adapter and Platform-authorized MCP integration.
5. Example DW package and end-to-end test suite.
6. Offline evaluation runner and production evaluation event contract.
7. Deployment examples (container/Kubernetes manifests), configuration reference, security guidance and operations runbook.

## 11. Deployment-specific configuration to finalize

These values are intentionally configurable and must be confirmed before production deployment:

- Flowable version, External Worker client/protocol, topic names, lock duration and retry parameters.
- Checkpoint backend and execution/correlation store technology.
- Event transport, webhook authentication/signature and delivery guarantees.
- Object storage provider, URI scheme, maximum artifact size and access policy.
- Global/per-Graph concurrency, request deadlines, shutdown grace period and retention periods.
- LLM Gateway endpoint, authentication, supported OpenAI-compatible features and model configuration.
- MCP server/session/credential contract.
- OpenTelemetry exporter/backend and trace propagation strategy.
- Policy for suspended executions during package rollout.

## 12. Traceability to architecture

The SRS implements the architecture decisions in `TECHNICAL_ARCHITECTURE.md`, especially:

- Flowable vs LangGraph orchestration boundary.
- Node / Component / Graph terminology.
- Python-native Graph definitions without SDK Graph Registry/version registry.
- Pydantic/JSON contracts and artifact references.
- Business vs technical error separation.
- LangGraph-owned checkpointing and both suspension/resume trigger paths.
- Durable event correlation, deduplication, atomic resume and at-least-once semantics.
- OpenAI-compatible LLM API, thin MCP/Flowable adapters, OpenTelemetry and asynchronous evaluation.

---

**End of SRS.**
