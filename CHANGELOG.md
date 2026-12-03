# Changelog

All notable changes to this repository are documented here.

## [0.2.0] — 2026-12-03

### Added

- Durable async invocation queue (`POST /v1/invocations?mode=async`) with polling
  and allowlisted webhook callbacks.
- Multi-replica HA Compose overlay, pod-kill/DB-restart smoke, chaos script and
  nightly HA/chaos workflow.
- Prometheus `/metrics`, DB query instrumentation, alert rules and Grafana
  dashboard assets.
- HTTP(S) artifact provider compatible with S3 presigned URLs.
- MCP Streamable HTTP JSON-RPC transport (initialize/session/JSON/SSE/tools.call).
- JSON Schema output mode for structured LLM responses.
- Generated API reference and OpenAPI snapshot with CI freshness checks.
- Node retry policies and lifecycle hooks.
- LLM/MCP child trace spans and trace retention.
- Evaluation baseline/candidate regression comparison (`eval-compare`).
- Mock workspace JSON-file durability.
- Release docs, changelog and supply-chain workflow.

### Changed

- Execution transitions are enforced by both stores; terminal states are
  immutable and retry requires an explicit policy.
- Error normalization separates contract validation from programming/data
  execution failures.
- Resource manifests require immutable `sha256` hashes; Graph input/output can
  pin JSON Schema resources.
- Correlation IDs are execution-scoped in sample flows and mock services.
- Python services and sample/mock packages are versioned at `0.2.0`.

### Security

- API token auth and scopes, request limits and in-process rate limiting.
- Event HMAC rotation with previous secrets.
- Optional Fernet encryption for event payloads at rest.
- Container base images and external Compose images pinned by digest.
- Runtime image installs from the frozen `uv.lock`.
- Debug traces are opt-in, token-protected and retention-bounded.

### Notes

- Delivery remains at-least-once; use execution IDs and idempotency keys for
  deduplication.
- Flowable owns BPMN orchestration; LangGraph owns Graph checkpoints.
- The debugger is read-only by default; Flowable write actions remain future work.

[0.2.0]: https://github.com/harrytech88/AI-Node-SDK/releases/tag/v0.2.0
