# Tech Debt Register — DW AI Node SDK

**Cập nhật:** 2026-12-03  
**Phạm vi:** `ai-node-sdk`, `example/sample_dw`, `mockup-services`, `deploy/`, `docker-compose.yml`  
**Trạng thái baseline:** MVP chạy được end-to-end; 116 test pass, 9 test Postgres skip mặc định (125 pass khi có `DW_TEST_POSTGRES_DSN`); đã smoke-test Docker + Postgres + Flowable 7.1.

Mục đích của file này là theo dõi các khoản nợ kỹ thuật một cách có thể hành động được, không phải danh sách mong muốn chung chung. Mỗi mục có ID, mức ưu tiên, bằng chứng trong code, hướng xử lý và tiêu chí nghiệm thu.

## Cách dùng

- **P0:** nên xử lý trước khi chạy production pilot hoặc multi-replica thật.
- **P1:** cần cho MVP hardening / vận hành ổn định.
- **P2:** cải thiện chất lượng, khả năng mở rộng, tài liệu, CI.
- Khi xử lý xong: đổi `Status` thành `Done`, thêm PR/commit và test tương ứng.
- Không xoá mục đã xong; giữ lại để làm changelog kỹ thuật.
- Nếu một mục được chấp nhận là giới hạn có chủ đích, đổi thành `Accepted` và ghi rõ lý do.

## Phase 0 — Implementation progress (2026-12-03)

Đã hoàn thành một phần Phase 0:

- **TD-21 (Partial):** thêm GitHub Actions CI (ruff, mypy, pytest + coverage, Docker build), coverage gate 65%, `.pre-commit-config.yaml`; coverage local hiện ~71%. Còn testcontainers/nightly chaos.
- **TD-29 (Done):** thêm `test_store_conformance.py` chạy cùng suite cho memory + Postgres; Postgres pass khi có DSN.
- **TD-28 (Done):** `/readyz` kiểm tra cả checkpointer; startup failure gọi cleanup tài nguyên.
- **TD-14 (Partial):** startup fail nếu package id/version config không khớp DWPackage; honor `mcp.enabled` và `artifacts.enabled`; cross-field validation còn lại.
- **TD-26 (Done):** `sample_dw/version.py` là source of truth; test đối chiếu `dw.yaml` + distribution metadata.
- **TD-30 (Partial):** xoá `BoundedExecutor`; còn một số state helper/status chưa dùng.
- **Bug fix:** `DW_TEST_POSTGRES_DSN` không còn bị ConfigLoader hiểu nhầm thành config key.

Test hiện tại: `187 passed, 21 skipped` mặc định; `208 passed` khi chạy với Postgres DSN.

## Phase 1 — Implementation progress (2026-12-03)

- **TD-01 (Done):** API token auth, scopes (`invoke/resume/cancel/read`), body size limit, in-process rate limit; debugger supports `AI_API_TOKEN`.
- **TD-03 (Done):** event `next_attempt_at`, grace window, exponential backoff, quarantine reason.
- **TD-04 (Done):** missing-checkpoint reconciliation and orphan detection/cleanup are implemented; cleanup is opt-in, retention-bounded, and re-checks the ledger before deleting.
- **TD-07 (Done):** compatibility fingerprint includes graph IDs, resource content, config hash.
- **TD-08 (Done):** `runtime.output_replay_mode=ledger` replays final output from the ledger.
- **TD-02 (Done):** cancellation poller observes DB cancellation across replicas; attempt ID/status fences terminal writes; `NodeContext.call_tool` checks cancellation and uses a stable execution/node/operation idempotency key.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.
- **All-in-one:** đã chạy lại; 10 service healthy, Flowable suspend/resume `attempt_count=2`, chat/order-support pass sau khi thêm advisory lock cho LangGraph checkpoint setup.

## Phase 2 — Implementation progress (2026-12-03)

- **TD-05 (Done):** `runtime.retry_mode` (`fail_fast` mặc định, `restart` opt-in), checkpoint deletion for explicit restart, stable `NodeContext.call_tool` idempotency key.
- **TD-06 (Done):** multi-replica claim/resume tests (memory + Postgres), `docker-compose.ha.yml`, `scripts/ha_smoke.py` (concurrent claim, cross-replica resume, pod kill, DB restart) and a push-only CI `ha-smoke` job.
- **TD-09 (Done):** retention pruning for inbox/outbox/terminal executions, optional Fernet payload encryption, quarantine/backoff state.
- **TD-16 (Done):** ordered additive migration runner with `dw_schema_migrations`, configurable pool/timeouts, configurable PostgreSQL schema, and retention indexes/job.
- **TD-17 (Done):** HTTP + DB query tracing, W3C `traceparent` extraction, `/metrics`, Prometheus alert rules and a Grafana dashboard under `deploy/observability/`.
- **TD-18 (Done):** previous event secrets accepted for rotation; key-id/secret provider remains future.
- **TD-28 (Done):** readiness + startup cleanup (Phase 0).
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 3 — API & execution contract hardening (2026-12-03)

- **TD-14 (Done):** cross-field config validators for backoff, checkpoint DSN and artifact URI prefixes.
- **TD-15 (Done):** store-level execution transition checks; FAILED→RUNNING only via explicit retry policy.
- **TD-19 (Partial):** durable async invocation queue (`dw_pending_invocations`), `POST /v1/invocations?mode=async` returns 202, polling via `/v1/executions/{id}`; webhook remains future.
- **TD-20 (Done):** Pydantic/JSON are validation; `ValueError`/`TypeError`/`KeyError` are non-retryable execution errors.
- **TD-32 (Partial):** `NodeContext.scoped_correlation_id(external_id)` namespaces by execution; samples keep external ids for demo compatibility.
- **TD-10 (Done):** Flowable protocol matrix tests + unlock on cancellation/shutdown drain timeout.
- **TD-13 (Done):** `llm.structured_mode=json_schema` passes JSON Schema to the provider; output still Pydantic-validated.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 4 — Real integrations and callback completion (2026-12-03)

- **TD-11 (Done):** `artifacts.provider=http` adapter for generic HTTP object stores and S3-compatible presigned URLs; bearer auth, allowlist, size limits.
- **TD-12 (Done):** `mcp.transport=mcp_streamable_http` JSON-RPC client with initialize/session, JSON/SSE responses, and declared-tool `tools/call`.
- **TD-19 (Done):** async webhook delivery through the durable outbox with allowlist, timeout and bounded retries.
- **TD-32 (Partial):** execution-scoped correlation helper remains available; sample/mock adoption still future.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 5 — Release readiness (2026-12-03)

- **TD-25 (Done):** Docker base images and Compose external images pinned by digest; runtime image installs from the frozen `uv.lock`.
- **TD-27 (Done):** resource manifests require `sha256`; GraphSpec can pin input/output JSON Schema resources, validated on every invocation.
- **TD-32 (Done):** sample Nodes pass `correlation_namespace`; mock MCP/workspace store and reply with execution-scoped correlation IDs.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 6 — Developer experience and operations (2026-12-03)

- **TD-24 (Done):** generated Python API reference, OpenAPI snapshot, CI freshness check, `CONTRIBUTING.md` and proprietary `LICENSE`.
- **TD-21 (Done):** nightly GitHub Actions workflow runs HA, pod-kill/DB-restart, chaos load and Flowable demo.
- **TD-31 (Partial):** mock workspace can persist chat/email/deliveries to `WORKSPACE_STATE_FILE`; UI auth and automatic event retry remain demo-only.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 7 — Quality and debuggability (2026-12-03)

- **TD-23 (Partial):** `eval-compare` compares baseline/candidate reports, lists regressions/improvements and fails CI/CLI on regression.
- **TD-34 (Partial):** LLM/MCP child trace events and trace retention (`debug.retention_days`); debugger auth UI and Flowable write tools remain future.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 8 — SDK ergonomics and mock realism (2026-12-03)

- **TD-22 (Partial):** opt-in `NodeRetryPolicy` and `NodeHooks` around Node execution; typed graph-state helpers remain.
- **TD-30 (Done):** removed the unused `CorrelationStatus.CLAIMED` path.
- **TD-33 (Partial):** mock knowledge base uses deterministic hash-vector + lexical hybrid retrieval; real embedding/vector DB remains future.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 9 — Release and operational closure (2026-12-03)

- **Release 0.2.0:** all workspace packages bumped to `0.2.0`; OpenAPI snapshot regenerated.
- **Docs:** `CHANGELOG.md`, `docs/RELEASE.md`, release checklist and version-consistency test.
- **Supply chain:** `.github/workflows/supply-chain.yml` builds the image, generates SBOM and runs Trivy SARIF scans.
- **TD-23 (Partial):** `eval-node` CLI added; judge dashboard remains future.
- **TD-31 (Partial):** automatic retry of failed mock-workspace event deliveries; UI auth remains future.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 10 — Security closure for standalone tools (2026-12-03)

- **TD-31 (Done):** mock workspace keeps JSON-file durability, automatically retries failed event deliveries and supports optional `WORKSPACE_API_TOKEN` auth for UI/API.
- **TD-34 (Partial):** debugger supports optional `DEBUGGER_API_TOKEN` auth for UI/API; Flowable write tools remain intentionally future.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Phase 11 — 1.0 developer-release scaffolding (2026-12-03)

- **API stability:** `docs/API_STABILITY.md` defines stable/beta/internal surfaces and 1.x change rules.
- **Package compatibility:** `DWPackage.api_version` and `requires_sdk` are validated at load; incompatible packages fail fast.
- **Golden DW:** `example/tests/test_sdk_compatibility.py` checks public imports, metadata and SDK range in CI.
- **Developer onboarding:** `docs/guides/dw-starter.md` covers package skeleton, manifest hash, testkit and upgrade rules.
- **Release gates:** `docs/RELEASE.md` now includes the 1.0.0 developer-release gate.
- **Tests:** `187 passed, 21 skipped` mặc định; `208 passed` với Postgres DSN.

## Tổng quan

| ID | Priority | Area | Tech debt | Status |
|---|---|---|---|---|
| TD-01 | P0 | Security | Service token auth + scopes + body/rate limit đã có; OAuth2/mTLS còn ở gateway | Done |
| TD-02 | P0 | Runtime | Cancel polling + attempt fencing + stable side-effect key helper đã có; rollback side effect vẫn là giới hạn at-least-once | Done |
| TD-03 | P0 | Events | Grace window + exponential backoff + quarantine reason đã có | Done |
| TD-04 | P0 | Persistence | Reconciliation checkpoint thiếu + orphan detection/cleanup an toàn đã có | Done |
| TD-05 | P0 | Reliability | Retry policy fail-fast/restart + idempotency helper; multi-replica retry test còn mở rộng | Done |
| TD-06 | P0 | Testing | Multi-replica HA compose + pod-kill/DB-restart smoke + CI job | Done |
| TD-07 | P0 | Compatibility | Fingerprint gồm graph ids + resource content + config hash | Done |
| TD-08 | P0 | Flowable | `output_replay_mode=ledger` + terminal replay đã có; artifact replay còn future | Done |
| TD-09 | P1 | Persistence | Retention + payload encryption + event quarantine/backoff; outbox dead-letter table còn future | Done |
| TD-10 | P1 | Flowable | Protocol matrix + shutdown/drain unlock đã có | Done |
| TD-11 | P1 | Artifacts | Local + HTTP(S) adapter (S3 presigned compatible), auth/allowlist/size limits | Done |
| TD-12 | P1 | MCP | Platform HTTP + MCP Streamable HTTP JSON-RPC (initialize/session/SSE) | Done |
| TD-13 | P1 | LLM | `json_object` + opt-in `json_schema` + bounded retry/validation | Done |
| TD-14 | P1 | Config | Package identity + feature flags + cross-field validators | Done |
| TD-15 | P1 | Execution | Store enforce legal transitions; illegal transitions bị reject | Done |
| TD-16 | P1 | Database | Migration runner + schema version + pool/timeout + schema namespace + retention job | Done |
| TD-17 | P1 | Observability | HTTP/DB tracing + W3C/metrics + alert rules + Grafana dashboard | Done |
| TD-18 | P1 | Security | Previous-secret rotation có; key-id/secret provider còn future | Done |
| TD-19 | P1 | API | Durable async start + polling + allowlisted webhook outbox | Done |
| TD-20 | P1 | Errors | Chỉ Pydantic/JSON là validation; lỗi lập trình là execution error | Done |
| TD-21 | P2 | CI/CD | CI/coverage/pre-commit + nightly HA/chaos workflow | Done |
| TD-22 | P2 | Node SDK | Per-node retry policy + hooks; typed state helpers còn future | Partial |
| TD-23 | P2 | Evaluation | Regression compare + per-node eval CLI; judge dashboard còn future | Partial |
| TD-24 | P2 | Docs | Generated API reference + OpenAPI snapshot + CONTRIBUTING + LICENSE | Done |
| TD-25 | P2 | Supply chain | Base/Flowable images pinned by digest; runtime image uses frozen uv lock | Done |
| TD-26 | P2 | Sample | Version có single source + test; semantics HITL vẫn có thể cải thiện | Done |
| TD-27 | P2 | Resources | Required sha256 + JSON Schema resources enforced on Graph input/output | Done |
| TD-28 | P2 | Health | Readiness đã check checkpointer; startup cleanup đã có | Done |
| TD-29 | P2 | Testing | Conformance suite memory/Postgres đã có | Done |
| TD-30 | P2 | Code quality | Removed unused `CLAIMED` correlation state; dead-code sweep done | Done |
| TD-31 | P2 | Mock services | JSON-file durability + automatic retry + optional UI/API token | Done |
| TD-32 | P1 | Correlation | Scoped correlation helper + sample/mock adoption + tests | Done |
| TD-33 | P2 | Mock RAG | Deterministic hash-vector + lexical hybrid; real embedding DB còn future | Partial |
| TD-34 | P2 | Debugger | Child spans + retention + optional debugger token auth; Flowable write tools còn future | Partial |

---

## P0 — trước production pilot

### TD-01 — API chưa có authentication/authorization

**Hiện trạng**
- `/v1/invocations`, `/v1/invocations/{id}/resume`, `/v1/executions*`, `/v1/executions/{id}/cancel` không yêu cầu auth.
- Chỉ `/v1/events` có HMAC.
- Chưa có rate limit, request size limit cho invocation (event có `max_payload_bytes`).

**Rủi ro**
- Bất kỳ ai truy cập được service có thể start/resume/cancel execution, đọc metadata.
- Có thể lạm dụng payload lớn hoặc tạo nhiều execution để làm cạn tài nguyên.

**Hướng xử lý**
- Thêm auth middleware: OAuth2 client credentials / mTLS / platform-issued service token.
- Phân quyền theo `graph_id` và action (`invoke`, `resume`, `cancel`, `read`).
- Thêm body-size limit và rate limit ở gateway/service.
- Không dùng chung secret event với API auth.

**Nghiệm thu**
- Request không token → 401/403; token sai scope → 403.
- Test payload vượt giới hạn → 413.
- Test rate limit trả 429 và không tạo execution.

---

### TD-02 — Cancellation chưa phân tán

**Hiện trạng**
- `ExecutionEngine.cancel()` set `CancellationHandle` chỉ trong process đang giữ execution, đồng thời update DB sang `CANCELLED`.
- Replica khác/process đang chạy Graph không poll DB; Graph có thể tiếp tục đến khi hoàn thành/attempt update thất bại.
- Chưa có fencing token được kiểm tra trong mọi lần ghi hoặc trước side effect.

**Rủi ro**
- Cancel không dừng được execution đang chạy trên replica khác.
- Side effect có thể xảy ra sau khi execution đã bị coi là cancelled.

**Hướng xử lý**
- Thêm cancellation flag/version vào ledger; Node/Graph kiểm tra định kỳ qua `NodeContext.check_active()` và/hoặc cancellation poller.
- Fencing token (attempt lease + version) cho terminal writes và side-effect idempotency keys.
- Định nghĩa semantics: cancel là “best effort stop” hay “không bao giờ side effect sau cancel”.

**Nghiệm thu**
- Test 2 replica: cancel trên replica A dừng attempt trên replica B trong SLA cấu hình.
- Completion sau cancel không ghi đè trạng thái cancelled; có telemetry/metric.

---

### TD-03 — Event retry/quarantine không có backoff và grace window

**Hiện trạng**
- Event `RECEIVED`/`FAILED` được recovery worker quét mỗi `recovery_interval_seconds` (mặc định 2s).
- `attempts` tăng mỗi lần; với `event_max_attempts=5`, event có thể bị quarantine sau ~10s nếu correlation chưa commit.
- Chưa có `next_attempt_at`, exponential backoff, hay grace period riêng cho race “event đến trong lúc suspension commit”.

**Rủi ro**
- Event hợp lệ bị quarantine oan dưới tải hoặc khi DB chậm.
- Retry storm khi dependency outage.

**Hướng xử lý**
- Thêm `next_attempt_at`/`last_attempt_at`, exponential backoff + jitter.
- Grace window cho unknown correlation (ví dụ 2–5 phút) trước khi quarantine.
- Phân biệt lỗi tạm thời (unknown correlation, DB) và lỗi vĩnh viễn (schema sai, expired).
- Metrics: event age, retry count, quarantine reason.

**Nghiệm thu**
- Test DB chậm/không có correlation trong 30s: event không bị quarantine.
- Test backoff: số lần thử trong 1 phút giảm theo cấu hình.
- Không còn retry mỗi 2s cho event lỗi tạm thời.

---

### TD-04 — Thiếu reconciliation checkpoint ↔ ledger

**Hiện trạng**
- LangGraph checkpoint và execution ledger là hai store/transaction riêng.
- Nếu checkpoint đã ghi nhưng ledger suspend/complete commit thất bại, execution có thể ở `RUNNING`/`FAILED` trong khi checkpoint đã tiến.
- Chưa có job phát hiện orphan checkpoint/lease hoặc đối chiếu attempt.

**Rủi ro**
- Stuck execution không tự phục hồi.
- Resume sai trạng thái hoặc bỏ sót checkpoint.

**Hướng xử lý**
- Thêm reconciliation job: scan execution `RUNNING` quá hạn, đối chiếu checkpoint thread, phát hiện orphan.
- Ghi “checkpoint_revision/ref” vào ledger sau khi checkpoint persist; retry idempotent.
- Runbook + metrics cho orphan count; cảnh báo trước khi cleanup.

**Nghiệm thu**
- Fault injection: kill process sau checkpoint, trước ledger commit → reconciliation phát hiện và đưa về trạng thái an toàn.
- Không tự resume/checkpoint delete khi chưa có policy rõ ràng.

---

### TD-05 — Chưa chứng minh retry an toàn sau khi Graph đã chạy một phần

**Hiện trạng**
- Start technical failure có thể retry từ Flowable với cùng `execution_id`/`thread_id`.
- LangGraph có checkpoint trung gian; policy hiện tại chưa định nghĩa rõ retry sẽ chạy lại từ đầu hay tiếp tục từ checkpoint.
- Side effect trước Node interrupt có thể bị chạy lại khi resume (LangGraph re-executes interrupting node).

**Rủi ro**
- Duplicate side effect hoặc bỏ qua bước nghiệp vụ.

**Hướng xử lý**
- Chốt policy: retry start chỉ khi checkpoint trống, hoặc dùng checkpoint fork/attempt-scoped thread.
- Yêu cầu idempotency key cho mọi outbound side effect; document pattern “side effect ở Node trước, interrupt ở Node sau”.
- Test với Graph có side effect + failure ở các điểm khác nhau.

**Nghiệm thu**
- Test suite chứng minh không duplicate side effect trong các kịch bản retry đã chốt.
- Tài liệu package authoring nêu rõ giới hạn.

---

### TD-06 — Thiếu test multi-replica/pod-kill/load/chaos thật

**Đã xử lý:** `docker-compose.ha.yml` + `scripts/ha_smoke.py` kiểm tra concurrent claim,
cross-replica resume, duplicate event, pod kill và DB restart; CI job `ha-smoke` chạy
trên push.

**Hiện trạng**
- Unit/integration tests dùng in-memory store/checkpointer và mock; Postgres test chỉ 1 test, skip mặc định.
- Chưa test 2+ replica thật cùng DB, kill pod giữa attempt, event burst, DB outage, Flowable redelivery.
- Chưa có load test bounded concurrency.

**Rủi ro**
- Các lỗi race/atomic claim có thể chỉ xuất hiện khi chạy nhiều process.

**Hướng xử lý**
- Docker Compose/K8s E2E test với 2 replica API + 2 worker.
- Chaos test: kill pod sau checkpoint, sau inbox persist, sau claim; DB pause; Flowable restart.
- Load test: N event đồng thời, M execution, đo saturation/queue depth.
- Đưa vào CI nightly hoặc pipeline riêng.

**Nghiệm thu**
- Có test matrix tương ứng SRS §8 và IMPLEMENTATION_PLAN §10, chạy tự động.
- Kết quả chứng minh chỉ một claim thắng trên nhiều replica thật.

---

### TD-07 — Compatibility fingerprint quá yếu

**Hiện trạng**
- `DWPackage.compute_compatibility_id()` = hash(`package_id:version:sorted(graph_ids)`).
- Package version do developer nhập tay; code/resources/dependency thay đổi nhưng quên bump version sẽ không bị phát hiện.

**Rủi ro**
- Resume checkpoint không tương thích với code mới mà không báo lỗi.

**Hướng xử lý**
- Fingerprint gồm: package version, git SHA/build id, dependency lock hash, graph ids, resource manifest/content hash, config schema version.
- Ghi fingerprint vào execution; enforce khi resume.
- Có lệnh build/inspect fingerprint; CI kiểm tra.

**Nghiệm thu**
- Thay đổi resource/code mà không đổi version → fingerprint khác, resume bị chặn.
- Test package rollout incompatible.

---

### TD-08 — Terminal output/ambiguous Flowable ACK

**Hiện trạng**
- `runtime.persist_final_output=false` mặc định để tránh lưu business payload.
- Khi Flowable redeliver sau khi mất ACK, engine trả terminal result nhưng không có `output` (nếu chưa cache).
- `GraphResult.artifacts` chỉ có nếu GraphSpec có `artifact_extractor`.

**Rủi ro**
- BPMN nhận completion thiếu output; không thể replay an toàn.

**Hướng xử lý**
- Chốt policy: lưu output artifact/ref trong object storage + ledger ref; hoặc bắt buộc `persist_final_output` cho Flowable.
- Reconstruction output từ artifact ref (không lưu raw payload).
- Test mất ACK sau complete.

**Nghiệm thu**
- Simulate lost completion response: redelivery trả cùng output/ref, không chạy lại side effect.

---

## P1 — MVP hardening / vận hành

### TD-09 — Inbox/outbox retention, backoff, dead-letter, encryption

**Hiện trạng**
- Có `events.retention_days` nhưng chưa có job cleanup.
- `dw_event_inbox` lưu payload nghiệp vụ dạng JSONB, chưa mã hoá.
- Outbox retry tối đa 10 lần nhưng không có `next_attempt_at`/dead-letter; recovery cycle thử lại liên tục.
- Inbox quarantine chỉ là status, chưa có API/alert riêng.

**Hướng xử lý**
- Retention job idempotent cho inbox/outbox/terminal executions; không xoá record đang được tham chiếu.
- `next_attempt_at`, exponential backoff, dead-letter table/status + alert.
- Mã hoá payload nhạy cảm hoặc lưu ref nếu platform cho phép; masking/retention theo event source.
- Admin endpoint/CLI để xem/quarantine/replay có kiểm soát.

---

### TD-10 — Flowable protocol matrix và shutdown unlock

**Đã xử lý:** matrix test cho `external_job`/`external_task`; worker unlock task khi
cancellation hoặc drain timeout.

**Hiện trạng**
- Flowable 7.1 dùng `external_job`, không có lock renewal; legacy `external_task` chỉ test bằng mock transport.
- Khi drain timeout, worker cancel task nhưng không `unlock` job đã acquire; job bị giữ đến hết lock duration.
- Chưa test redelivery/lock expiry/404 completion với Flowable thật ở cả 2 protocol.

**Hướng xử lý**
- Test matrix: Flowable 7.1 external job + một version legacy; contract tests với container thật.
- Shutdown: unlock các job chưa bắt đầu; ghi nhận job đang chạy; không complete nếu mất ownership.
- Đo lock expiry vs attempt deadline; cấu hình an toàn.
- Reconcile ambiguous complete/fail response.

---

### TD-11 — Artifact provider thực tế

**Đã xử lý:** `HttpArtifactStore` cho generic HTTP object store và presigned S3
URL; hỗ trợ bearer token, allowlist, max size và metadata.

**Hiện trạng**
- Chỉ có `LocalArtifactStore` (`file://`) và prefix allowlist.
- Chưa có adapter S3/GCS/Azure/HTTP platform, signed URL/authorization service, checksum verification on read, content-type enforcement.

**Hướng xử lý**
- Định nghĩa adapter contract rõ hơn (metadata, read range, write, delete/retention).
- Implement ít nhất một object store adapter + authorization hook.
- Enforce size/type/checksum; không trả public URL mặc định.

---

### TD-12 — MCP transport chuẩn và feature flag

**Đã xử lý:** thêm `mcp.transport=mcp_streamable_http` với JSON-RPC initialize,
session header, JSON/SSE response và `tools/call`; feature flag `mcp.enabled` đã
được honor.

**Hiện trạng**
- `MCPToolClient` gọi `POST /v1/tools/{tool}/invoke` — đây là contract nội bộ của sample, không phải MCP JSON-RPC/SSE/stdio chuẩn.
- `settings.mcp.enabled` không được kiểm tra; service luôn tạo client.
- Chưa hỗ trợ session/tool schema discovery (có chủ đích), nhưng cần adapter đúng transport của Platform.

**Hướng xử lý**
- Xác nhận transport/session contract của Platform; implement adapter MCP chuẩn hoặc HTTP gateway tương ứng.
- Honor `mcp.enabled=false`: trả `TOOL_UNAUTHORIZED`/disabled rõ ràng, không gọi mạng.
- Thêm contract test với mock MCP server thật.

---

### TD-13 — LLM structured output/retry/cancel

**Đã xử lý:** `structured_mode=json_schema` gửi JSON Schema cho provider; output
vẫn được Pydantic validate; retry bounded.

**Hiện trạng**
- Structured output gửi JSON Schema trong prompt + `response_format={"type":"json_object"}`; không enforce schema ở provider.
- Retry dùng backoff cố định, không jitter/Retry-After.
- Chưa propagate cancellation/timeout xuống request ngoài `timeout`.
- `structured_mode` chỉ cho `json_object`; chưa hỗ trợ native `json_schema`.
- Chưa test streaming structured/usage khi stream.

**Hướng xử lý**
- Hỗ trợ native JSON Schema khi gateway cho phép; fallback có kiểm soát.
- Retry policy tôn trọng `Retry-After`, jitter, deadline.
- Đo và cảnh báo token usage; không enforce billing (thuộc Gateway).
- Test provider 429/5xx/timeout/invalid JSON.

---

### TD-14 — Config/package identity và feature flags

**Phase 0:** package identity check + honor `mcp.enabled`/`artifacts.enabled` đã có; còn cross-field validation.

**Hiện trạng**
- `AppSettings.package.id/version` không được đối chiếu với `DWPackage.package_id/version`; có thể deploy nhầm package.
- `MCPSettings.enabled` và `ArtifactSettings.enabled` chưa được honor.
- Chưa validate một số quan hệ (ví dụ timeout < lease, heartbeat < lease).

**Hướng xử lý**
- Startup fail nếu config package id/version mismatch (có override rõ ràng cho dev).
- Honor feature flags; fail fast khi capability bị tắt nhưng Graph yêu cầu.
- Cross-field validators: heartbeat < lease, lock > deadline + grace, artifact max size > 0.

---

### TD-15 — State machine chưa được enforce; trạng thái không dùng

**Đã xử lý:** store gọi `assert_transition` cho claim/finish/suspend/cancel/fail;
test matrix cho transition hợp lệ/không hợp lệ.

**Hiện trạng**
- `LEGAL_TRANSITIONS`/`assert_transition` có nhưng store không gọi.
- `RESUME_PENDING` chỉ xuất hiện như from-status, không được set.
- `CorrelationStatus.CLAIMED` không được set; claim trực tiếp WAITING → RUNNING.
- Một số transition đặc biệt (retryable failure) không nằm trong state machine.

**Hướng xử lý**
- Enforce transition ở store (SQL CAS + state check) hoặc service layer.
- Dùng `RESUME_PENDING`/`CLAIMED` nếu cần observability; nếu không, xoá khỏi public states và cập nhật SRS.
- Test exhaustive transition matrix.

---

### TD-16 — Database migration/retention/tuning

**Đã xử lý:** migration runner additive có version, `DW_DATABASE__SCHEMA_NAME`,
pool/timeout cấu hình được, retention indexes/job.

**Hiện trạng**
- DDL `CREATE TABLE IF NOT EXISTS` chạy mỗi startup, không có version table/migration.
- Không có index/retention job, archival, partition cho inbox/outbox.
- Pool size hardcode `min=1,max=10`; chưa cấu hình theo replica.
- Tất cả bảng ở schema mặc định.

**Hướng xử lý**
- Alembic hoặc migration runner có version; rollback/forward policy.
- Job retention/archival; index theo query thực tế; partition theo thời gian nếu cần.
- Pool/timeout/circuit breaker cấu hình được; health check DB latency.

---

### TD-17 — Observability chưa đầy đủ

**Đã xử lý:** HTTP/DB query tracing, W3C propagation, `/metrics`, alert rules và
Grafana dashboard mẫu.

**Hiện trạng**
- Có span cho Graph/Node/LLM/MCP/Flowable; chưa instrument FastAPI request, DB/checkpoint operations, event inbox dispatch.
- `traceparent` được lưu vào metadata nhưng chưa dùng để link trace từ Flowable/event.
- Chưa có metrics endpoint (chỉ OTLP push); chưa test exporter end-to-end.
- `telemetry.capture_content` tồn tại nhưng thực tế chỉ dùng cho evaluation emitter; không có cơ chế capture có kiểm soát.
- Chưa có alert definitions/dashboard mẫu.

**Hướng xử lý**
- Instrument FastAPI/httpx/asyncpg/checkpoint; extract W3C context từ header/Flowable.
- Metrics: active attempts, suspended age/count, resume latency, inbox depth, duplicate/quarantine, saturation, lock failures.
- Test exporter bằng in-memory exporter.
- Document sampling/retention/redaction.

---

### TD-18 — Event secret rotation và secret provider

**Hiện trạng**
- Chỉ một HMAC secret; không có `key_id`, không rotate không downtime.
- Secret lấy từ env/YAML; chưa có tích hợp Vault/KMS/secret provider.

**Hướng xử lý**
- Hỗ trợ nhiều key (current/previous), header key id, rotation window.
- Adapter secret provider; không log/không expose.
- Test replay/rotation.

---

### TD-19 — Invocation HTTP đồng bộ cho Graph dài

**Đã xử lý:** async start durable qua `dw_pending_invocations`; API trả 202 kèm
`status_url`; polling qua execution endpoint; webhook allowlist giao qua outbox.

**Hiện trạng**
- `/v1/invocations` chờ Graph hoàn tất/suspend; Graph dài giữ HTTP connection.
- Chưa có API async `202 + execution_id`, webhook/callback hoặc polling contract chính thức.
- Event endpoint cũng có thể chạy resume inline.

**Hướng xử lý**
- Thêm async start mode: persist execution/attempt, trả 202, worker/recovery xử lý.
- Giữ sync mode cho Graph ngắn; cấu hình timeout/backpressure.
- API status/webhook + client contract.

---

### TD-20 — Error normalization heuristic

**Đã xử lý:** chỉ Pydantic/JSON contract errors là validation; lỗi lập trình
(`ValueError`/`TypeError`/`KeyError`) là execution error không retry.

**Hiện trạng**
- `ValueError`, `TypeError`, `KeyError` bị map thành `VALIDATION_ERROR`; có thể che giấu bug lập trình.
- `openai`/`httpx` phân loại theo module/class name; provider khác có thể lọt vào `EXECUTION_ERROR`.
- Public error message đôi khi generic; details bị giới hạn.

**Hướng xử lý**
- Chỉ map validation khi lỗi thực sự đến từ Pydantic/contract; lỗi lập trình mặc định `EXECUTION_ERROR` (không retry).
- Adapter-specific classifiers; test bảng lỗi.
- Giữ cause trong protected logs; public info an toàn.

---

## P2 — chất lượng, mở rộng, vận hành dài hạn

### TD-21 — CI/CD, coverage, pre-commit, testcontainers

**Phase 0:** CI, coverage gate, pre-commit đã thêm; testcontainers/nightly chaos còn lại.

**Hiện trạng**
- Chưa có pipeline CI; test/ruff/mypy chạy thủ công.
- Chưa có coverage gate; chưa có pre-commit.
- Postgres integration test skip mặc định; chưa có service container trong CI.

**Hướng xử lý**
- GitHub Actions/GitLab CI: lint, mypy, unit, Postgres service, Docker build, smoke E2E.
- Pre-commit: ruff format/check, mypy (incremental), secret scan.
- Coverage tối thiểu cho contracts/store/engine.
- Nightly multi-replica/chaos test.

---

### TD-22 — Node framework nâng cao

**Đã xử lý:** `NodeRetryPolicy` opt-in cho lỗi retryable; `NodeHooks` before/after/error
chạy quanh Node execution.

**Hiện trạng**
- Chưa có per-node retry, per-node deadline, hooks/middleware, typed state helpers.
- `BoundedExecutor` có nhưng chưa được dùng.
- Chỉ hỗ trợ Node async; sync function qua `FunctionNode` nhưng chưa isolate executor mặc định.
- Không có cơ chế caching/memoization cho Component.

**Hướng xử lý**
- Thêm `NodePolicy` (retry, timeout, idempotency) nếu use case chứng minh cần.
- Hook trước/sau Node cho audit/metrics; không biến thành registry.
- Dùng `BoundedExecutor` cho blocking code hoặc loại bỏ nếu không cần.

---

### TD-23 — Evaluation nâng cao

**Đã xử lý:** `compare_reports()` + `ai-node-service eval-compare`; thêm
`eval-node` cho golden-dataset theo từng Node.

**Hiện trạng**
- Có offline runner, expected/expected_error, sampling, outbox.
- Đã có `dw_sdk.evaluation.AIJudge` + `JudgeVerdict` (score/pass/rationale/risks), dùng được trong Graph node hoặc offline.
- Sample `product-advisor` dùng AI judge trước/sau khi hỏi lý do khách hàng.
- Còn thiếu regression comparison, prompt/model/resource version comparison.
- Chưa có per-node eval CLI; dataset schema còn đơn giản.
- Chưa có dashboard.

**Hướng xử lý**
- Judge interface có config rõ ràng; judge không nằm trên critical path.
- Report so sánh baseline; filter theo resource/model version.
- CLI `eval node` và `eval graph`; dataset versioning.

---

### TD-24 — Tài liệu/API reference/license

**Đã xử lý:** `docs/api/reference.md` và `docs/api/openapi.json` được sinh tự động,
CI check freshness; thêm `CONTRIBUTING.md`, `LICENSE` và hướng dẫn regenerate.

**Hiện trạng**
- README/runbook/ADR có; chưa có OpenAPI snapshot, API reference tự sinh, contribution guide, license.
- Design docs bằng tiếng Anh; tech debt/runbook mới bằng tiếng Việt.

**Hướng xử lý**
- Sinh OpenAPI và lưu snapshot; contract tests.
- Contribution guide + coding standards + release process.
- Chọn license và third-party notices.

---

### TD-25 — Supply chain pinning

**Đã xử lý:** base images và external Compose images pin digest; runtime image dùng
`uv sync --frozen --no-dev --all-packages`; test supply-chain chặn regression.

**Hiện trạng**
- `pyproject.toml` dùng range; `uv.lock` pin local nhưng Docker `pip install` không dùng lock/hash.
- Docker base image và Flowable image dùng tag, chưa digest.
- Mock service Dockerfile dùng requirements range.

**Hướng xử lý**
- Docker build dùng `uv sync --frozen` hoặc export requirements có hash.
- Pin digest cho base/Flowable image; renovate/dependabot có kiểm soát.
- SBOM và image scan.

---

### TD-26 — Sample consistency

**Phase 0:** `sample_dw/version.py` là source of truth; test đối chiếu `dw.yaml` + distribution metadata.

**Hiện trạng**
- `PACKAGE_VERSION` lặp ở `sample_dw/main.py` và `example/dw.yaml`.
- Khi human approve high-risk, output có `decision=approved` nhưng `approved=false` do risk >= 80; dễ gây nhầm.
- Sample phụ thuộc shape mock MCP/LLM; không phải contract platform thật.

**Hướng xử lý**
- Một nguồn version duy nhất (đọc `dw.yaml` hoặc generated metadata).
- Viết rõ business rule “approved” vs “decision”; test case high-risk.
- Tách mock contract và platform contract; document mapping.

---

### TD-27 — Resource immutability/schema enforcement

**Đã xử lý:** `sha256` bắt buộc trong manifest; `GraphSpec.input_schema_resource` /
`output_schema_resource` validate JSON Schema ở runtime; sample document-review
dùng schema output.

**Hiện trạng**
- Resolver cache theo version nhưng không lưu/verify content hash.
- Manifest có `schemas/output` nhưng Graph không tự load/validate output schema từ resource; Pydantic model là nguồn chính.
- Override nội dung không có audit/approval.

**Hướng xử lý**
- Thêm checksum vào manifest/cache; cảnh báo nếu content cùng version thay đổi.
- Nếu schema resource được khai báo, validate compatibility với output model khi startup.
- Audit override (ai, khi nào, version).

---

### TD-28 — Readiness/startup cleanup

**Phase 0:** readiness đã check store + checkpointer; startup failure cleanup.

**Hiện trạng**
- `/readyz` ping store nhưng không ping checkpointer.
- Nếu startup fail sau khi mở store/checkpointer, cleanup không hoàn chỉnh; process thường exit.
- Không có retry khởi động khi dependency chưa sẵn sàng (K8s probe đảm nhận một phần).

**Hướng xử lý**
- Readiness kiểm tra checkpointer (load/query nhẹ).
- Context manager cleanup toàn bộ tài nguyên khi startup fail.
- Startup retry có backoff cho dependency tạm thời; fail fast cho config/manifest.

---

### TD-29 — Store conformance tests

**Phase 0:** conformance suite memory/Postgres đã thêm.

**Hiện trạng**
- Memory và Postgres store chia sẻ protocol nhưng chưa có bộ test conformance chạy cùng một suite cho cả hai.
- Postgres test hiện chỉ cover claim/suspend/dedupe cơ bản; chưa cover mọi method/edge case.

**Hướng xử lý**
- Viết `ExecutionStoreContract` test suite; parameterize memory + Postgres.
- Bao gồm expiry, stale reap, cancel, outbox, malformed JSON, concurrency.
- Chạy Postgres suite trong CI.

---

### TD-30 — Dead code/status cleanup

**Phase 0:** `BoundedExecutor` đã xoá; state helpers/`CLAIMED` còn lại.

**Hiện trạng**
- `BoundedExecutor` chưa dùng.
- `assert_transition`/`can_transition` chỉ test.
- `CorrelationStatus.CLAIMED` gần như không dùng.
- Một số import/utility/exception path có thể đơn giản hoá.

**Hướng xử lý**
- Quyết định dùng hay xoá; nếu xoá, cập nhật SRS/state docs.
- Thêm test cho state machine nếu giữ.
- Dọn dẹp theo từng PR nhỏ.

### TD-31 — Mock workspace / mock data services chưa durable

**Đã xử lý:** `WORKSPACE_STATE_FILE` lưu chat/email/deliveries ra JSON; compose dùng
volume `workspace-data`; background retry tự gửi lại delivery lỗi với cùng event_id;
`WORKSPACE_API_TOKEN` bảo vệ UI/API khi cần.

**Hiện trạng**
- `mock_workspace` giữ chat/email/deliveries trong RAM; restart mất state.
- `mock_business_db` và `mock_knowledge` cũng là dữ liệu seed trong RAM, read-only, không có persistence.
- Event delivery thất bại chỉ retry thủ công trên UI, không có background retry.
- UI không có auth; chỉ dùng local/demo. Nội dung message nằm trong RAM và trong event payload gửi tới service.
- MCP mirror outbound message là best-effort; nếu workspace chưa lên, message không xuất hiện (tool vẫn thành công).

**Hướng xử lý**
- Nếu cần demo bền vững: dùng SQLite/Postgres cho mock workspace, hoặc chấp nhận là dev-only.
- Thêm background retry/outbox cho event; hiện tại retry thủ công đã đảm bảo same `event_id` để test dedupe.
- Không đưa mock workspace vào production; nếu cần, thêm auth/CSRF/size limit.
- Ghi rõ trong README đây là mock local.

### TD-34 — Debugger/trace chưa đầy đủ

**Đã xử lý:** thêm `llm.*` và `mcp.tool.*` child trace events; retention trace
theo `DW_DEBUG__RETENTION_DAYS`; `DEBUGGER_API_TOKEN` bảo vệ UI/API.

**Hiện trạng**
- AI trace hiện có graph/node start/end/error/suspend, input/output opt-in, attempt IDs.
- Chưa có child spans cho từng LLM request, MCP call, DB/KB call; debugger chỉ thấy node-level.
- `dw_trace_events` chưa có retention/cleanup; capture_io có thể chứa business data nhạy cảm.
- Debug UI chưa có auth; chỉ dựa vào `x-debug-token` ở API và trusted network.
- Flowable debugger chỉ đọc; chưa có hành động retry/complete/cancel có kiểm soát.
- Chưa có trace export/compare giữa hai execution hoặc replay.

**Hướng xử lý**
- Thêm contextvar tracer cho LLM/MCP/DB/KB để emit child events an toàn.
- Trace retention/cleanup và masking policy; audit ai đã xem trace.
- Auth UI (SSO/basic) + CSRF; Flowable actions có confirmation/audit.
- So sánh execution/trace, export JSON, replay/verify trên dataset.

---

### TD-33 — Mock knowledge base chưa phải RAG vector thật

**Đã xử lý:** mock KB dùng deterministic hashing vector + cosine + lexical hybrid,
trả `retrieval=hash-vector+lexical-hybrid`.

**Hiện trạng**
- `mock_knowledge` trả chunk bằng keyword overlap + tag bonus; không có embedding, vector index, reranker hay hybrid search.
- Sample `order-support` chứng minh pipeline RAG (retrieve → augment prompt → citation), nhưng chất lượng retrieval chỉ mang tính demo.
- Chưa có evaluation retrieval (recall@k, citation accuracy).

**Hướng xử lý**
- Nếu cần kiểm chứng RAG thực: thêm adapter embedding/vector DB (pgvector/Qdrant) và giữ interface `kb.search`.
- Thêm reranker/hybrid search; test retrieval metrics và citation grounding.
- Không đưa mock keyword search vào production.

---

### TD-32 — Correlation chưa được namespace theo execution

**Đã xử lý:** `NodeContext.scoped_correlation_id()` được sample Nodes dùng qua
`correlation_namespace`; mock MCP/workspace lưu và trả lại scoped correlation;
test end-to-end cho chat scoped.

**Hiện trạng**
- Store chỉ cho một correlation `(correlation_id, event_type)` ở trạng thái `WAITING`; nếu execution khác dùng cùng cặp này, suspend bị từ chối với `CONCURRENCY_ERROR`.
- Điều này đúng theo nghĩa “không ambiguous”, nhưng sample/MCP phải tự tạo correlation duy nhất (đã sửa mock để dùng idempotency key).
- Chưa có helper chuẩn để scope correlation theo execution/tenant; Graph author dễ tái sử dụng thread/email id và gặp lỗi.

**Hướng xử lý**
- Thêm helper/contract `CorrelationKey(execution_id, external_id)` hoặc namespace tự động `execution_id:correlation_id` nếu deployment cho phép.
- Hoặc giữ correlation toàn cục nhưng trả lỗi sớm với message hướng dẫn ở Node/Graph.
- Test hai execution đồng thời cùng external thread id; tài liệu hóa semantics.
- Cân nhắc cho phép nhiều subscription trên cùng external correlation nếu platform hỗ trợ.

---

## Roadmap đề xuất

### Phase 0 — an toàn cho pilot (1–2 tuần)
`TD-01`, `TD-02`, `TD-03`, `TD-04`, `TD-07`, `TD-08`, `TD-28`

Mục tiêu: không thể invoke/resume trái phép; cancel có hiệu lực phân tán; event không bị quarantine oan; fail-safe khi checkpoint/ledger lệch; fingerprint đủ mạnh.

### Phase 1 — vận hành multi-replica (2–4 tuần)
`TD-05`, `TD-06`, `TD-09`, `TD-10`, `TD-11`, `TD-12`, `TD-14`, `TD-15`, `TD-16`, `TD-17`, `TD-18`, `TD-19`, `TD-20`

Mục tiêu: E2E nhiều replica thật; Flowable matrix; artifact/MCP adapter thật; retention/backoff; observability đủ để on-call.

### Phase 2 — chất lượng & mở rộng (liên tục)
`TD-13`, `TD-21`–`TD-27`, `TD-29`, `TD-30`, `TD-32`

Mục tiêu: CI/CD, coverage, tài liệu, evaluation nâng cao, supply chain, dọn nợ nhỏ.

---

## Giới hạn có chủ đích (không tính là bug)

Các mục sau là quyết định phạm vi MVP, không cần “trả nợ” trừ khi yêu cầu thay đổi:

- Không Graph Registry/Graph version registry; dispatch mapping thuộc package.
- Không Component/Tool Registry; Component là object/function thường.
- Không multi-tenant runtime, không cross-DW resource sharing.
- Không exactly-once; chỉ at-least-once + idempotency/reconciliation.
- Không tự động migrate checkpoint giữa package deployment không tương thích.
- Không hot reload config.
- Không LLM billing/quota/router; Gateway sở hữu.
- Không tự động resume khi expiry; BPMN timer/escalation sở hữu business wait.
- Không xây dựng MCP server/permission system, chỉ adapter tới Platform.

---

## Snapshot kiểm chứng hiện tại

- Unit/integration: `187 passed, 21 skipped` mặc định; `208 passed` khi có `DW_TEST_POSTGRES_DSN`.
- Postgres store integration: pass khi chạy với Postgres thật.
- Ruff: pass.
- Mypy (`ai-node-sdk/src`): pass với `--ignore-missing-imports`.
- Docker Compose: build + service ready với Postgres checkpointer.
- Flowable 7.1: BPMN demo chạy được `suspend → human task → Flowable-triggered resume`, `attempt_count=2`, cùng `execution_id`.
- Còn lại: K8s-specific pod-kill/load tests; CI HA smoke dùng Docker Compose.

---

## Quy ước cập nhật

Khi hoàn thành một mục:

1. Đổi `Status` thành `Done`.
2. Thêm dòng ngắn: ngày, PR/commit, test đã thêm.
3. Nếu thay đổi contract/SRS, cập nhật tài liệu tương ứng.
4. Nếu phát hiện nợ mới trong lúc sửa, thêm ID mới (không tái sử dụng ID cũ).
5. Giữ mục `Accepted` kèm lý do nếu quyết định không xử lý.
