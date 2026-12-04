# Tech Debt Register — DW AI Node SDK

**Updated:** 2026-12-04<br>
**Scope:** `ai-node-sdk`, `example/sample_dw`, `mockup-services`, `deploy/`, `tools/`
**Release baseline:** `1.0.0` (`v1.0.0`)

This is the current, actionable register. Historical phase notes are intentionally
compressed into the summary at the end; the source of truth for current state is
the status table below.

## Status legend

- **Done:** implemented, tested and documented.
- **Partial:** main path implemented; a future extension is explicitly scoped.
- **Accepted:** deliberate limitation; not planned unless requirements change.

## Current status

| ID | Priority | Area | Status | Current state |
|---|---|---|---|---|
| TD-01 | P0 | Security | Done | Service token auth, scopes, body limits, rate limit; OAuth2/mTLS stays at gateway |
| TD-02 | P0 | Runtime | Done | Distributed cancel poller, attempt fencing, stable side-effect keys |
| TD-03 | P0 | Events | Done | Grace window, exponential backoff, quarantine reasons |
| TD-04 | P0 | Persistence | Done | Missing-checkpoint reconciliation + opt-in orphan cleanup |
| TD-05 | P0 | Reliability | Done | `fail_fast` default, opt-in `restart`, checkpoint deletion, idempotency helper |
| TD-06 | P0 | Testing | Done | HA compose, concurrent claim/resume, pod kill, DB restart, CI smoke |
| TD-07 | P0 | Compatibility | Done | Fingerprint covers package identity, graph ids, resources and config |
| TD-08 | P0 | Flowable | Done | Ledger terminal output replay + Flowable ambiguous ACK handling |
| TD-09 | P1 | Persistence | Done | Inbox/outbox/execution retention, payload encryption, event quarantine |
| TD-10 | P1 | Flowable | Done | Protocol matrix + shutdown/drain unlock |
| TD-11 | P1 | Artifacts | Done | Local + HTTP(S) adapter, S3-presigned compatible, allowlist and size limits |
| TD-12 | P1 | MCP | Done | Platform HTTP + MCP Streamable HTTP JSON-RPC (initialize/session/SSE) |
| TD-13 | P1 | LLM | Done | `json_object` + opt-in `json_schema`, bounded retry and validation |
| TD-14 | P1 | Config | Done | Package identity, feature flags, cross-field validators |
| TD-15 | P1 | Execution | Done | Store-enforced legal transitions; terminal state immutable |
| TD-16 | P1 | Database | Done | Versioned additive migrations, schema namespace, pool tuning, retention indexes |
| TD-17 | P1 | Observability | Done | HTTP/DB tracing, W3C propagation, metrics, alerts, dashboard |
| TD-18 | P1 | Security | Done | Previous event secrets accepted during rotation |
| TD-19 | P1 | API | Done | Durable async start, polling, allowlisted webhook outbox |
| TD-20 | P1 | Errors | Done | Pydantic/JSON are validation; programming/data bugs are execution errors |
| TD-21 | P2 | CI/CD | Done | CI, coverage gate, pre-commit, nightly HA/chaos |
| TD-22 | P2 | Node SDK | Partial | Retry policy + lifecycle hooks done; typed graph-state helpers remain |
| TD-23 | P2 | Evaluation | Partial | Regression compare + per-node eval CLI done; judge dashboard remains |
| TD-24 | P2 | Docs | Done | API reference, OpenAPI snapshot, contribution guide, license |
| TD-25 | P2 | Supply chain | Done | Digest-pinned images, frozen uv lock, SBOM/Trivy workflow |
| TD-26 | P2 | Sample | Done | Single version source and metadata tests |
| TD-27 | P2 | Resources | Done | Required `sha256`, pinned JSON Schema validation for Graph IO |
| TD-28 | P2 | Health | Done | Readiness checks store + checkpointer; startup cleanup |
| TD-29 | P2 | Testing | Done | Memory/Postgres conformance suite |
| TD-30 | P2 | Code quality | Done | Removed unused `BoundedExecutor` path and `CLAIMED` correlation state |
| TD-31 | P2 | Mock services | Done | JSON-file durability, automatic delivery retry, optional token auth |
| TD-32 | P1 | Correlation | Done | Scoped correlation helper + sample/mock adoption + tests |
| TD-33 | P2 | Mock RAG | Partial | Hash-vector + lexical hybrid; real embedding/vector DB remains future |
| TD-34 | P2 | Debugger | Partial | Child spans, retention, token auth; Flowable write tools/RBAC remain |

## Open items

### TD-22 — Typed graph-state helpers

Current:

- `NodeRetryPolicy` and `NodeHooks` are implemented.
- Deadline/cancellation are available through `NodeContext`.

Remaining:

- typed helpers for Graph state access/update patterns;
- optional middleware conventions beyond hooks.

Acceptance:

- a DW can opt into typed state helpers without importing SDK internals;
- helpers are additive in `1.x`.

### TD-23 — Evaluation dashboard

Current:

- `eval`, `eval-node`, `eval-compare`;
- regression comparison and non-zero exit on regression.

Remaining:

- judge dashboard / historical result comparison UI.

This is not required for SDK correctness.

### TD-33 — Real embedding/vector database

Current:

- deterministic hash-vector + lexical hybrid in the mock knowledge base.

Remaining:

- adapter for a real embedding/vector store (pgvector, Qdrant, etc.) in the
  deployment layer.

Decision: keep this deployment-specific; do not couple the SDK core to one
vector database.

### TD-34 — Debugger write tools

Current:

- graph/node + LLM/MCP child spans;
- trace retention;
- optional `DEBUGGER_API_TOKEN` for UI/API;
- read-only Flowable inspection.

Remaining:

- Flowable retry/complete/cancel actions;
- RBAC, audit trail, CSRF and confirmation flow.

Decision: read-only debugger is safer until an identity/audit model exists.

## Accepted limitations

These are deliberate boundaries, not release blockers:

- **At-least-once delivery**, never exactly-once. Use idempotency keys and
  reconciliation.
- **Flowable owns BPMN**; LangGraph owns Graph state/checkpoints. The SDK does
  not add a workflow/checkpoint engine.
- **OAuth2/mTLS** terminates at the platform gateway.
- **Secret provider/key-id rotation** beyond previous-secret support is
  deployment-specific.
- **Mock RAG** is a demo, not a production vector database.
- **Flowable write tools** are out of scope until RBAC/audit exists.
- **Kubernetes-specific chaos/load** is external to this repository; the repo
  provides Compose HA and nightly chaos.
- **Multi-tenant runtime** and cross-DW resource sharing are out of scope.

## Phase summary

- **Phase 0:** CI, coverage gate, conformance tests, readiness/startup cleanup,
  package identity.
- **Phase 1:** API auth/scopes, distributed cancellation, event backoff,
  reconciliation, ledger replay, fingerprinting.
- **Phase 2:** multi-replica HA, pod kill, DB restart, retention, DB migrations,
  metrics/alerts.
- **Phase 3:** state enforcement, error taxonomy, config validation, async
  invocation, Flowable drain unlock, JSON Schema output, correlation helper.
- **Phase 4:** HTTP/S3 artifact adapter, MCP Streamable HTTP, webhook callbacks.
- **Phase 5:** digest-pinned images, frozen lockfile, resource hashes, schema
  enforcement, scoped correlation adoption.
- **Phase 6:** generated API docs, OpenAPI snapshot, contribution/license docs,
  nightly chaos, mock workspace durability.
- **Phase 7:** evaluation regression CLI, LLM/MCP child spans, trace retention.
- **Phase 8:** node retry/hooks, dead-state cleanup, hash-vector mock RAG.
- **Phase 9:** `1.0.0` release, changelog, release checklist, supply-chain
  workflow, per-node eval, mock delivery retry.
- **Phase 10:** optional tokens for debugger and mock workspace.
- **Phase 11:** API stability contract, `requiresSdk`, golden DW, DW starter guide.
- **Post-1.0:** standalone `create-dw` 1.0.0 scaffolding tool
  (`create-dw-v1.0.0`).

## Verification snapshot

- Unit/integration: `196 passed, 21 skipped` without Postgres DSN;
  `217 passed` with `DW_TEST_POSTGRES_DSN`.
- Coverage: 75.58% (gate 65%).
- Ruff and Mypy pass.
- All-in-one and HA smoke pass on Docker Compose.
- `create-dw` generated project matrix passes lint, compile and tests.

## Updating this register

1. Change status only when code + tests + docs exist.
2. For Partial items, keep the remaining work and acceptance criteria explicit.
3. Add a new ID for new debt; do not reuse historical IDs.
4. Keep Accepted limitations only when the boundary is intentional.
