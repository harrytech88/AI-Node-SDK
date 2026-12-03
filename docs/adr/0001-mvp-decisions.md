# ADR 0001 — MVP implementation decisions

Status: accepted for the MVP baseline. These are deployment decisions left
configurable by `TECHNICAL_ARCHITECTURE.md` §24; they can be replaced behind the
same adapter contracts.

## Runtime and libraries

- Python 3.11+ (development and CI use 3.12), async-first.
- LangGraph 1.x with checkpoint postgres adapter 3.x.
- Pydantic v2 validates all wire/service contracts.
- FastAPI + Uvicorn for the reference HTTP service.
- OpenAI Python SDK against an OpenAI-compatible gateway.

## Flowable

- Target Flowable **7.1.0** via `flowable/flowable-rest:7.1.0`.
- Flowable 7.1 exposes the **External Worker Job REST API** at
  `/flowable-rest/external-job-api` (`/acquire/jobs`, `.../complete`,
  `.../bpmnError`, `.../fail`, `/unacquire/jobs`). The adapter defaults to this
  protocol (`flowable.protocol: external_job`).
- A legacy `external_task` mode is implemented for deployments exposing
  `/external-task/fetchAndLock`, `.../complete`, `.../failure`, and
  `.../extendLock`.
- Flowable 7.1 external jobs have no lock-extension endpoint. The worker does not
  pretend to renew; configure `lock_seconds` longer than the attempt deadline.
  The legacy protocol renews locks only while an attempt is actively executing.
- One External Task/Job is one attempt. Suspension completes the job; a later
  BPMN task resumes the same `execution_id`.

## Durable stores

- PostgreSQL 16 is the reference backend.
- LangGraph checkpoints live in LangGraph-owned tables (`AsyncPostgresSaver`).
- The execution ledger, attempts, correlations, event inbox and evaluation
  outbox live in separate `dw_*` tables (`PostgresExecutionStore`).
- The ledger never copies Graph state. `final_output` is only stored when
  `runtime.persist_final_output=true` (audit/idempotent replay opt-in).
- Resume claims use `SELECT … FOR UPDATE` plus compare-and-set status checks.
- In-memory implementations exist only for tests/local development.

## Event ingress and identity

- Synchronous HTTPS ingress with HMAC-SHA256 over the raw body
  (`x-dw-signature`), plus event-id deduplication and occurrence-time skew checks.
- Accepted events are persisted before acknowledgement.
- `execution_id` is stable; every attempt has a new `attempt_id`; Flowable job
  ids are per delivery, never logical execution identity.

## Artifacts and MCP

- `ArtifactRef` is the only way large/binary content crosses service boundaries.
- The sample uses a confined local file adapter (`file://`); production should use
  the platform object store adapter with signed/authorized access.
- MCP access is a thin, explicit endpoint adapter
  (`POST /v1/tools/{tool}/invoke`) with a package allowlist. The SDK does not
  discover tools or grant permissions.

## Observability and evaluation

- OpenTelemetry traces/metrics; OTLP HTTP exporter when configured.
- Content capture and raw prompt/response persistence are off by default.
- Production evaluation uses a durable outbox and asynchronous publishing;
  failures never change business outcomes.

## Delivery semantics

- At-least-once, never exactly-once. Idempotency keys are used for sample tool
  calls. Duplicate events and duplicate resume claims are rejected/quarantined.
- Incompatible package deployments fail with `PACKAGE_INCOMPATIBLE` and require an
  explicit drain/migrate/expire procedure.
