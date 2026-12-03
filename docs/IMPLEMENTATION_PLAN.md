# Implementation Plan — Digital Worker AI Node SDK

**Document ID:** DW-SDK-IMPL | **Version:** 1.0 | **Status:** MVP baseline | **Date:** 2026-12-02  
**Related documents:** `TECHNICAL_ARCHITECTURE.md`, `SRS.md`

## 1. Purpose

This plan translates the agreed architecture and SRS into an implementation sequence for the Python `dw-sdk` and the AI Node Service hosting one DW package per deployment. It defines work packages, dependencies, deliverables, acceptance gates, and the recommended MVP order.

The highest-risk capability is durable long-running execution: coordinating LangGraph checkpoints, execution metadata, Flowable External Tasks, event delivery, and concurrent resume attempts. Prove this early.

## 2. Principles and boundaries

- **Flowable** owns business workflow, routing, timers, escalation, BPMN human tasks, and business-level retry.
- **LangGraph** owns Graph topology, execution state, interrupts, checkpoints, and resume semantics.
- **DW SDK** owns Node contracts/lifecycle, `NodeContext`, resource resolution, LLM application API, common components, error normalization, and instrumentation.
- **AI Node Service** owns service lifecycle, package-owned Graph dispatch, execution coordination, event correlation, and resume dispatch.
- **DW package** owns business Nodes, native Python Graph definitions, capability manifests/resources, and package configuration.
- **Platform** owns LLM Gateway, MCP servers/permissions, secrets, event ingress, and artifact storage.
- A **Node** is an independently executable unit; a **Component** is a reusable building block inside a Node; a **Graph** is a workflow of Nodes orchestrated by LangGraph.
- Do not build a custom workflow engine, Graph engine, checkpoint engine, scheduler, Graph/Component/Tool registry, memory manager, or remote resource marketplace.
- Assume at-least-once delivery. Use idempotency, deduplication, atomic claims, and reconciliation; do not promise exactly-once execution.
- Runtime is async-first with bounded concurrency, bounded executors, explicit deadlines, and graceful shutdown.
- Never rely on in-memory state or fire-and-forget asyncio tasks for durable work.

## 3. Scope

### In scope

`dw-sdk`; AI Node Service reference application; Node/Component conventions; Pydantic contracts; error model; unified configuration; package-local capability resources; OpenAI-compatible LLM adapter; thin authorized MCP adapter; `ArtifactRef`; native LangGraph dispatch; durable checkpoint and execution coordination; synchronous execution; suspension/resume; HITL; Flowable External Worker; OpenTelemetry; offline and asynchronous production evaluation; sample DW; tests; container/Kubernetes examples; runbooks.

### Out of scope

BPMN or Graph engine replacement; custom Graph DSL; SDK Graph Registry; Component or Tool Registry; custom checkpoint engine; multi-tenant runtime; cross-DW communication/resource sharing; LLM billing/router gateway; visual Graph editor; evaluation dashboard; guaranteed checkpoint compatibility across incompatible package deployments.

## 4. Suggested repository layout

```text
dw-platform/
├── pyproject.toml
├── packages/dw-sdk/src/dw_sdk/
│   ├── contracts/ errors/ node/ context/ components/
│   ├── config/ resources/ llm/ mcp/ artifacts/
│   ├── observability/ evaluation/ testing/
│   └── __init__.py
├── services/ai-node-service/src/ai_node_service/
│   ├── app/ dispatch/ runtime/ execution/
│   ├── persistence/ events/ flowable/ health/
├── examples/sample-dw/
│   ├── dw.yaml config/ nodes/ graphs/ resources/ tests/
├── integrations/
├── deploy/docker/
├── deploy/kubernetes/
└── docs/guides/ docs/reference/ docs/operations/
```

Start as a monorepo so SDK, service, examples, and integration tests evolve together. Split packages only if separate release cycles become necessary.

## 5. Decisions to confirm early

| Decision | Required confirmation |
|---|---|
| Python and dependency baseline | Supported Python minor; pinned LangGraph/LangChain and SDK versions |
| Flowable | Exact version, External Task protocol/client, lock, completion and failure semantics |
| Checkpoint backend | Durable LangGraph-supported backend shared by replicas |
| Execution ledger | Transactional store with unique constraints and atomic compare-and-set/claim |
| Event ingress | Authentication, event identity, durable acknowledgement, retry contract |
| Artifact storage | URI scheme, access authorization, checksum/size metadata |
| MCP | Platform transport, authentication/session, tool naming and error envelope |
| LLM Gateway | OpenAI-compatible endpoint, required headers and metadata |
| Telemetry | OTLP endpoint, sampling, redaction and retention |

Define interfaces and local test adapters early, but do not call the runtime production-durable until real shared backends are integrated and tested.

## 6. Work package overview

| ID | Work package | Dependencies | Priority |
|---|---|---|---|
| WP-0 | Project foundation and decisions | — | P0 |
| WP-1 | Contracts and error model | WP-0 | P0 |
| WP-2 | Node SDK core | WP-1 | P0 |
| WP-3 | Configuration and resources | WP-1 | P0 |
| WP-4 | LangGraph integration / synchronous vertical slice | WP-1, WP-2 | P0 |
| WP-5 | Durable checkpoint and execution coordination | WP-4 | P0, critical |
| WP-6 | Suspension, event ingress, dual resume | WP-5 | P0, critical |
| WP-7 | Flowable External Worker | WP-4, WP-6 | P0 |
| WP-8 | LLM, MCP, artifact integrations | WP-1, WP-2 | P1 |
| WP-9 | Observability and evaluation | WP-2, WP-4 | P1 |
| WP-10 | Sample DW, deployment, hardening, release | All | P0 |

WP-8 and WP-9 can progress in parallel, but must not delay the durable suspend/resume proof.

## 7. Detailed work packages

### WP-0 — Project foundation

**Tasks**
- [ ] Create repository and package layout.
- [ ] Configure `pyproject.toml`, lockfile, dependency groups, editable installs.
- [ ] Add formatter, linter, type checker, test runner, pre-commit and CI.
- [ ] Pin Python and key framework versions.
- [ ] Add minimal AI Node Service container and local development configuration.
- [ ] Record ADRs for Flowable, checkpoint backend, execution store, event ingress, artifact storage.
- [ ] Define environment and secret-injection conventions.

**Deliverables:** repository, CI, container skeleton, dependency policy, decision log.  
**Acceptance:** clean checkout installs, tests, builds the SDK, and builds the service container.

### WP-1 — Contracts and error model

**Tasks**
- [ ] Define Pydantic contracts: `GraphInvocation`, `GraphResult`, `ArtifactRef`, execution metadata, inbound event envelope.
- [ ] Define IDs: stable `execution_id`; per-attempt `attempt_id`; per-Flowable-task `external_task_id`; event `event_id`; `correlation_id`.
- [ ] Define result states: `COMPLETED`, `SUSPENDED`, `BUSINESS_ERROR`, `TECHNICAL_ERROR`, `CANCELLED`.
- [ ] Define `BusinessError` with stable code, safe message, structured details, optional BPMN mapping.
- [ ] Define normalized technical categories: validation, resource, LLM, tool, timeout, execution, checkpoint, correlation, concurrency, cancellation, internal.
- [ ] Include retryability and safe diagnostic metadata; never leak secrets or raw prompts.
- [ ] Define serialization and envelope compatibility policy; provide sample JSON.

**Deliverables:** typed contracts, error hierarchy, contract tests.  
**Acceptance:** valid envelopes round-trip; invalid envelopes fail predictably; business and technical failures remain distinct.

### WP-2 — Node SDK core

**Tasks**
- [ ] Implement one lightweight `BaseNode` contract with typed input/output and async execution.
- [ ] Implement `NodeContext` as a fresh instance per Node execution.
- [ ] Expose execution metadata, logger/tracer, resource resolver, LLM/MCP/artifact capabilities through context.
- [ ] Keep mutable execution data off shared Node instances and service-scoped clients.
- [ ] Reuse only safe clients with connection pooling.
- [ ] Keep Components as ordinary reusable objects/functions; no mandatory `BaseComponent` or registry.
- [ ] Add prompt builder, context builder, parser, or validator only when sample use cases justify them.
- [ ] Add test helpers and Node authoring examples.

**Deliverables:** `BaseNode`, `NodeContext`, Component conventions, test utilities, developer guide.  
**Acceptance:** concurrent executions of the same reusable Node do not leak state/context; errors are normalized with original cause retained.

### WP-3 — Configuration and resources

**Configuration tasks**
- [ ] Define module-owned Pydantic settings schemas and one bootstrap loader.
- [ ] Enforce precedence: runtime override → environment → config files → defaults.
- [ ] Inject secrets via environment/secret provider; prohibit plaintext credentials in YAML.
- [ ] Validate at startup; hot reload is not required for MVP.

**Resource tasks**
- [ ] Define package-local `manifest.yaml`.
- [ ] Support Instruction, Prompt, Template, Schema, Sample.
- [ ] Separate resource ID, version, metadata, and content.
- [ ] Resolve package resources and explicit runtime overrides.
- [ ] Treat published versions as immutable; allow resource versions independent of DW package version.
- [ ] Fail explicitly for missing resource/version; never silently fall back.
- [ ] Validate manifests at startup; cache immutable content by version when safe.
- [ ] Prevent cross-DW resource resolution.

**Deliverables:** config loader, schemas, manifest format, resolver, sample resource bundle.  
**Acceptance:** tests prove precedence, secret safety, validation, version pinning, overrides, and deterministic missing-resource errors.

### WP-4 — LangGraph integration and synchronous vertical slice

**Tasks**
- [ ] Define package entry point and explicit package-owned `graph_id` → Graph builder mapping.
- [ ] Use native Python LangGraph APIs; no SDK Graph Registry or YAML DSL.
- [ ] Add Graph-specific Pydantic input/output validation.
- [ ] Implement invocation adapter and propagate execution/attempt IDs, deadlines, cancellation, trace context.
- [ ] Return final Graph output only; keep intermediate state internal.
- [ ] Define dependency/config injection for Graphs.
- [ ] Build sample with at least two Nodes and two Graphs.
- [ ] Use in-memory checkpointing only for local/unit tests, clearly marked non-durable.

**Deliverables:** dispatch interface, LangGraph adapter, runnable sample DW.  
**Acceptance:** local invocation selects correct Graph, validates input/output, executes Nodes, and returns standard envelope without adding an SDK registry.

### WP-5 — Durable checkpoint and execution coordination

**Important separation**
1. LangGraph checkpoint backend owns Graph state/checkpoint data.
2. Execution coordination store owns lifecycle metadata, attempts, correlation subscriptions, event inbox/deduplication, and atomic resume claims.

The coordination store must not duplicate LangGraph Graph state.

**Tasks**
- [ ] Integrate a durable LangGraph-supported checkpoint backend.
- [ ] Define execution/attempt repository interfaces.
- [ ] Implement states: `PENDING`, `RUNNING`, `WAITING_EXTERNAL`, `WAITING_HUMAN`, `RESUME_PENDING`, `COMPLETED`, `FAILED`, `CANCELLED`.
- [ ] Enforce legal transitions transactionally.
- [ ] Preserve `execution_id` across the logical Graph lifetime; create a new `attempt_id` for every start/resume.
- [ ] Persist checkpoint/thread reference, Graph ID, package compatibility metadata, timestamps, and safe failure information.
- [ ] Store correlation subscriptions separately from Graph state.
- [ ] Implement atomic resume claim (compare-and-set/transaction) so only one contender wins.
- [ ] Make attempt creation and terminal transitions idempotent.
- [ ] Define retention and cleanup for terminal/expired/cancelled executions.
- [ ] Add integration tests against the actual selected backends.

**Deliverables:** durable checkpoint configuration/adapter, execution ledger, state machine, atomic claim.  
**Acceptance:** suspend, terminate Pod, resume from another replica; concurrent claims cannot both win.

### WP-6 — Suspension, event ingress, and dual resume

**Suspension**
- [ ] Define standard `SUSPENDED` attempt result.
- [ ] Persist LangGraph interrupt/checkpoint before acknowledging suspension.
- [ ] Persist waiting state and correlation subscription safely.
- [ ] Release worker capacity and complete/acknowledge the current Flowable task per adapter contract.
- [ ] Never retain worker lock/process while waiting.
- [ ] Handle event-arrival-during-suspension-commit race; no lost wake-up.

**Event ingress**
- [ ] Define event envelope: `event_id`, `correlation_id`, type, payload, source identity, timestamp.
- [ ] Authenticate source and validate schema.
- [ ] Persist accepted event in durable inbox before acknowledging delivery.
- [ ] Deduplicate by stable event identity.
- [ ] Resolve correlation to a waiting execution and validate expected event type.
- [ ] Atomically claim execution for resume.
- [ ] Route payload into LangGraph resume input.
- [ ] Quarantine/report unknown, expired, duplicate, or ambiguous events.

**Dual resume and HITL**
- [ ] Implement event-triggered resume.
- [ ] Implement Flowable-triggered resume through a new External Task.
- [ ] Route both through the same atomic claim/resume coordinator.
- [ ] Preserve `execution_id`; create unique `attempt_id` per attempt.
- [ ] Support HITL approve, reject, and edit.
- [ ] Support synchronous interaction, asynchronous request-response, and event-driven wait where no response may arrive.
- [ ] Define cancellation/expiry. Expiry does not resume automatically unless configured.
- [ ] Allow BPMN timer/escalation independently; resume with timeout event only when explicitly designed.

**Recovery**
- [ ] Test duplicate event, replica race, Pod restart while suspended.
- [ ] Recover event persisted but not dispatched.
- [ ] Recover abandoned resume claim safely using lease/fencing or equivalent.
- [ ] Reconcile Flowable redelivery, stale locks, and ambiguous completion acknowledgement.
- [ ] Use downstream idempotency keys for external side effects where supported.
- [ ] Never claim exactly-once execution.

**Deliverables:** durable inbox/correlation, suspension coordinator, both resume paths, HITL example, recovery tests.  
**Acceptance:** Graph sends request/message, checkpoints, suspends and releases worker; after Pod restart an authenticated event resumes same execution. Duplicate events/racing replicas cannot run concurrent resumes. BPMN timer can escalate independently.

### WP-7 — Flowable External Worker

**Tasks**
- [ ] Confirm target Flowable version and External Task semantics.
- [ ] Implement bounded task acquisition/concurrency.
- [ ] Map Flowable variables to standard invocation envelope.
- [ ] Validate Graph ID, execution ID, input, artifacts, metadata.
- [ ] Invoke AI Node Service coordinator.
- [ ] Map `COMPLETED` to task completion with final output.
- [ ] Map `SUSPENDED` to successful completion/acknowledgement with suspension receipt so BPMN can wait/escalate.
- [ ] Map `BusinessError` to configured BPMN business error.
- [ ] Map `TechnicalError` to External Task failure/retry based on normalized retryability and Flowable policy.
- [ ] Renew lock only while actively processing; never during Graph suspension.
- [ ] Graceful stop: stop fetching, drain or safely release active tasks, never acknowledge unpersisted suspension.
- [ ] Test against selected Flowable version or faithful protocol fixture.

**Deliverables:** External Worker adapter, mapping docs, BPMN sample.  
**Acceptance:** BPMN handles completed/business/technical/suspended outcomes and resumes same logical execution via a new task.

### WP-8 — LLM, MCP, and artifacts

**LLM**
- [ ] Define provider-neutral `LLMService`.
- [ ] Implement OpenAI-compatible adapter using OpenAI Python SDK.
- [ ] Support model, endpoint, auth, timeout, metadata, usage normalization where available.
- [ ] Propagate deadline/cancellation where supported.
- [ ] Do not log raw prompts/responses by default.
- [ ] Leave billing, quotas, token budgets, routing to Gateway.

**MCP**
- [ ] Confirm Platform MCP transport/session contract.
- [ ] Provide thin access to explicitly declared and Platform-authorized tools.
- [ ] Never grant permissions or expose server credentials.
- [ ] Normalize errors and trace tool calls; LangGraph controls tool orchestration.

**Artifacts**
- [ ] Define `ArtifactRef` validation/serialization.
- [ ] Implement adapter for metadata lookup and authorized access.
- [ ] Keep binaries out of Flowable variables and ordinary JSON.
- [ ] Support generated artifact references; validate size/type/checksum/access where available.

**Deliverables:** LLM, MCP, and artifact adapters/contracts.  
**Acceptance:** sample Node calls LLM, calls one authorized MCP tool, and reads/writes artifact references; unauthorized access fails safely.

### WP-9 — Observability and evaluation

**Observability**
- [ ] Add OpenTelemetry tracing/metrics.
- [ ] Instrument Flowable task → service request → execution/attempt → Graph → Node → LLM/tool → checkpoint/event/resume.
- [ ] Propagate W3C trace context where available.
- [ ] Add structured logs with execution/attempt identifiers.
- [ ] Measure active attempts, suspended executions, resume latency, queue depth, saturation, retries, failures, deduplication.
- [ ] Redact secrets/sensitive fields; raw prompts/responses off by default.
- [ ] Document sampling and retention.

**Evaluation**
- [ ] Implement offline Node/Graph runner with golden/sample datasets.
- [ ] Validate structured outputs; optional AI-as-Judge behind explicit config.
- [ ] Define evaluation event schema.
- [ ] Emit production evaluation via durable transport/outbox.
- [ ] Process evaluation asynchronously outside critical path.
- [ ] Evaluation transport failure must not alter business result.
- [ ] Do not use fire-and-forget asyncio tasks as sole durability mechanism.

**Deliverables:** telemetry, offline evaluation CLI/helpers, production evaluation event contract.  
**Acceptance:** trace follows full lifecycle; evaluation can be delayed/disabled without changing Graph result.

### WP-10 — Sample DW, deployment, hardening, release

**Sample must demonstrate**
- [ ] Two or more Python Nodes and two native LangGraph Graphs.
- [ ] Graph-specific Pydantic input/output.
- [ ] Manifest and versioned resources; config precedence and secret injection.
- [ ] LLM structured output, one authorized MCP call, large ArtifactRef.
- [ ] Flowable start/final completion; BusinessError and TechnicalError mapping.
- [ ] Synchronous call, async request-response, event-driven wait.
- [ ] Event-triggered and Flowable-triggered resume.
- [ ] HITL approve/reject/edit.
- [ ] Duplicate/racing event protection and Pod restart recovery.
- [ ] OpenTelemetry traces/metrics; offline and async production evaluation.

**Deployment/operations**
- [ ] Production container, non-root user, minimal dependencies.
- [ ] Kubernetes Deployment/Service, ConfigMap/Secret refs, probes, requests/limits, termination grace.
- [ ] Shared checkpoint and execution stores across replicas.
- [ ] Configure bounded concurrency, pools, deadlines, timeouts.
- [ ] Validate config/manifests at startup; fail readiness on invalid configuration.
- [ ] Stop acquiring tasks and drain active attempts gracefully; preserve suspended executions.
- [ ] Document backup/restore, retention, expiry, cancellation, cleanup.
- [ ] Define package compatibility policy for in-flight/suspended executions.
- [ ] Runbooks: stuck execution, duplicate event, checkpoint failure, Flowable redelivery, dependency outage.
- [ ] Security review: secrets, event auth, artifact authorization, logs, package isolation.

**Acceptance:** all SRS MUST requirements pass; sample runs with multiple replicas and shared durable stores; operational runbooks cover deployment, restart, recovery, and cleanup.

## 8. Milestones and exit gates

| Milestone | Scope | Exit criteria |
|---|---|---|
| M0 — Foundation | WP-0, WP-1 skeleton | Repo/CI, pinned deps, ADRs, service skeleton |
| M1 — First Graph | WP-1 to WP-4 synchronous path | Local package dispatches native Graph and returns validated output |
| M2 — Durable resume proof | Minimum WP-5/WP-6 | Checkpoint, suspend, release worker, Pod restart, resume same execution |
| M3 — Flowable integration | WP-7 and both resume paths | BPMN starts, waits/escalates, and resumes through new External Task |
| M4 — Platform capabilities | WP-8 and remaining WP-3 | LLM, authorized MCP, ArtifactRef work through adapters |
| M5 — Operability | WP-9 and deployment hardening | Traces, metrics, offline and durable async evaluation |
| M6 — MVP RC | WP-10, complete SRS | E2E suite and runbooks pass; limitations documented |

These are capability milestones, not calendar estimates. Estimate after backend and Flowable choices are confirmed.

## 9. First vertical slice — do this before broad SDK work

1. Sample DW exposes one `graph_id`.
2. Flowable External Task (or protocol-faithful test driver initially) sends `execution_id` and input.
3. Service creates an attempt and dispatches Graph.
4. Graph executes a Node and reaches LangGraph interrupt/wait.
5. Checkpoint is durably persisted.
6. Ledger records `WAITING_EXTERNAL` and correlation subscription.
7. Attempt returns `SUSPENDED`; worker slot and Flowable task lock are released.
8. Terminate the service Pod.
9. Authenticated event arrives and is durably written to inbox.
10. Correlation finds waiting execution; atomic claim succeeds.
11. New attempt starts with same `execution_id`, new `attempt_id`.
12. LangGraph loads checkpoint and resumes with event payload.
13. Graph completes and returns final output.
14. Trace links original attempt, suspension, event, and resumed attempt.

Do not broaden into advanced Components, full MCP, or optional evaluation before this works.

## 10. Reliability test matrix

| Failure/race | Expected behavior |
|---|---|
| Duplicate event | Deduplicate; no concurrent duplicate resume |
| Two replicas claim same execution | One atomic claim succeeds |
| Event arrives during suspension commit | Durable event is eventually consumed; no lost wake-up |
| Pod dies after checkpoint, before ack | Redelivery/reconciliation avoids unsafe duplicate execution |
| Pod dies after inbox persist, before dispatch | Recovery scans pending durable inbox |
| Resume crashes after claim | Lease/fencing/recovery permits safe retry without two active resumes |
| Flowable ack is lost | Redelivery reconciled by execution/attempt identity |
| No reply arrives | Remains waiting until expiry/cancel; BPMN timer can proceed independently |
| Timeout should resume Graph | Only explicit timeout event resumes |
| Incompatible package deployed | Explicit drain/migrate/expire; never silently resume incompatible state |
| Checkpoint store unavailable | Do not acknowledge durable suspension; return technical failure |
| Unauthenticated event | Reject before trusted acceptance |
| Unauthorized artifact | Reject without leaking contents/credentials |

“One atomic claim winner” is not a guarantee of exactly-once execution or side effects.

## 11. Retry and idempotency policy

| Layer | Responsibility |
|---|---|
| Provider adapter | Narrow bounded retries for transient network/rate-limit/server errors |
| Node/Graph | Retry only when explicitly defined and safe by Graph author |
| Execution coordinator | Prevent duplicate/concurrent resume; recover abandoned claims safely |
| Flowable | BPMN/External Task retry policy for technical failures |
| External side effect | Stable idempotency key when downstream supports it |

Avoid retry amplification across LLM, Node, Graph, and Flowable. Business errors are not retried by default. Validation/resource errors are normally permanent. Checkpoint failure must never be reported as successful suspension until durability is confirmed.

## 12. Testing strategy

**Unit:** Pydantic contracts; Node lifecycle and context isolation; config precedence; resource manifests/versioning; error classification; event validation/dedup/correlation; state transitions and idempotency.

**Integration:** LangGraph + durable checkpoint; execution ledger; event inbox/recovery; selected Flowable version; LLM/MCP contract mocks; artifact adapter; OpenTelemetry exporter.

**End-to-end:** normal completion, BusinessError, TechnicalError, suspend/resume through both paths, HITL, duplicate events, replica race, Pod restart, no-response timer/escalation.

**Load/resilience:** saturate bounded concurrency; kill Pod during active and suspended execution; event bursts; dependency outage; graceful shutdown; blocking sync call isolation.

## 13. Definition of Done

A work package is Done only when:
- [ ] Behavior matches Architecture/SRS and ownership boundaries.
- [ ] Public contracts/errors are documented.
- [ ] Unit and relevant integration tests pass.
- [ ] Logs/traces do not expose secrets or raw prompts by default.
- [ ] Concurrency, timeouts, resource bounds, and retry behavior are explicit.
- [ ] Failure modes and recovery behavior are documented.
- [ ] Runnable example exists; CI is green; dependencies are pinned.
- [ ] No unintended registry, scheduler, workflow engine, or duplicate Graph state store was introduced.

MVP is Done when every SRS MUST requirement passes, the complete sample DW passes E2E tests, and deployment/recovery runbooks are usable.

## 14. Main risks and mitigations

| Risk | Mitigation |
|---|---|
| Checkpoint/ledger inconsistency | Explicit commit ordering, idempotent transitions, reconciliation, fault injection |
| Event arrives during suspend transition | Durable inbox plus post-commit pending-event scan or transactional coordination |
| Concurrent replica resumes | Atomic claim with lease/fencing and attempt identity |
| Flowable semantics misunderstood | Verify exact version early with integration tests |
| Checkpoint incompatible after rollout | Compatibility marker and explicit drain/migrate/expire policy |
| Retry amplification and duplicate side effects | Layered retry ownership, bounded deadlines, idempotency keys |
| Unbounded tasks/blocking calls | Bounded concurrency/executor, backpressure, cancellation |
| Sensitive data leaks to telemetry | Redaction by default, allowlisted attributes, protected logs |
| Platform contract changes | Thin adapters and contract tests |

## 15. Production readiness checklist

- [ ] Shared durable checkpoint backend and transactional execution store configured.
- [ ] Event authentication, durable inbox, acknowledgement, and recovery verified.
- [ ] Flowable lock/complete/failure semantics verified.
- [ ] Artifact authorization and MCP/LLM secret injection verified.
- [ ] Global/per-Graph concurrency, deadlines, and timeouts configured.
- [ ] Startup/readiness/liveness and graceful termination tested.
- [ ] OpenTelemetry export, redaction, sampling, retention configured.
- [ ] Suspended execution expiry/retention and package rollout policy documented.
- [ ] Backup/restore and recovery runbooks tested.
- [ ] Security review completed.

## 16. Deployment-specific values to leave configurable

Flowable version/client; checkpoint and ledger technologies; event transport/webhook; artifact provider/URI; MCP transport and authorization; LLM Gateway extensions; concurrency/deadlines/lock durations/retention; evaluation transport; trace propagation/retention; in-flight execution policy during package rollout.

## 17. Final recommendation

Treat **durable suspend/resume as the first architectural proof**, not a late feature. Node abstractions and LLM wrappers are comparatively straightforward; the distributed lifecycle across LangGraph, Flowable, events, persistence, and Kubernetes is the principal production risk.

Recommended order: foundation/contracts → Node core/resources → synchronous Graph → durable checkpoint/ledger → suspend/release/restart/resume → Flowable integration → LLM/MCP/artifacts → observability/evaluation/hardening → full SRS acceptance.
