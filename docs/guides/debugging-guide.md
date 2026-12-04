# Debug Guide — DW Debugger

**Công cụ:** `tools/dw-debugger`  
**Phiên bản tài liệu:** 2026-12-03  
**Phạm vi:** debug AI Node Service, LangGraph, Flowable và các mock service trong repo.

DW Debugger là công cụ **độc lập**, không thuộc DW package, không nằm trong image
AI Node Service và không được delivery cùng DW. Nó chỉ đọc dữ liệu để hỗ trợ
debug/verify/cải tiến DW.

---

## 1. Debugger làm được gì?

Debugger kết hợp hai nguồn dữ liệu:

```text
AI Node Service
  ├── execution metadata
  ├── attempt metadata
  ├── node/graph trace events (opt-in)
  └── LangGraph checkpoint state

Flowable REST API
  ├── runtime/history process instance
  ├── historic activity instances
  ├── runtime/history tasks
  └── runtime/history variables
```

Giao diện trả lời các câu hỏi:

- Execution đang ở trạng thái nào? Đã chạy mấy attempt?
- Node nào đã chạy, mất bao lâu, thành công hay lỗi?
- Input/output của từng Node là gì?
- Graph đang dừng ở đâu, còn interrupt nào?
- Flowable đã chạy activity nào, task nào, biến nào?
- Một execution do Flowable trigger có resume đúng không?
- AI judge/refinement/RAG có tạo ra output như mong đợi không?

---

## 2. Kiến trúc

```text
Browser
  │
  ▼
DW Debugger backend :8100
  ├── /api/ai/* ───────────────► AI Node Service :8000
  ├── /api/debug/case ─────────► AI + Flowable
  └── /api/flowable/* ─────────► Flowable REST :8080
```

Debugger **không ghi** vào execution/checkpoint/Flowable. Nó chỉ gọi các endpoint
đọc.

Các file chính:

```text
tools/dw-debugger/
├── dw_debugger/app.py          # FastAPI backend + proxy clients
├── dw_debugger/static/index.html
├── Dockerfile
└── README.md
```

---

## 3. Bật tracing trước khi debug

### 3.1 Vì sao phải bật?

Mặc định AI Node Service **không** lưu input/output của Node. Điều này bảo vệ dữ
liệu nghiệp vụ. Debugger vẫn đọc được execution metadata, nhưng muốn thấy timeline
Node và input/output phải bật debug trace.

### 3.2 Cấu hình

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `DW_DEBUG__ENABLED` | `false` | Bật trace events + debug endpoints |
| `DW_DEBUG__CAPTURE_IO` | `false` | Lưu input/output của graph/node |
| `DW_DEBUG__API_TOKEN` | rỗng | Token cho debug endpoints (`x-debug-token`) |
| `DW_DEBUG__MAX_EVENTS` | `2000` | Giới hạn event trả về |
| `DW_DEBUG__MAX_PAYLOAD_CHARS` | `20000` | Giới hạn payload trace |

Mặc định an toàn:

```yaml
debug:
  enabled: false
  capture_io: false
```

### 3.3 Chạy Docker với debug trace

```bash
DW_DEBUG_ENABLED=true \
DW_DEBUG_CAPTURE_IO=true \
DW_DEBUG_API_TOKEN=debug-token \
  docker compose --profile app --profile debug up -d --build --force-recreate \
  ai-node-service dw-debugger
```

Nếu đang dùng Flowable:

```bash
docker compose --profile flowable up -d flowable flowable-worker
```

Nếu service đang chạy không có debug, phải `--force-recreate ai-node-service`.
Chỉ set biến môi trường không làm container đang chạy tự bật trace.

> `dw-debugger` depends_on `ai-node-service`, nên khi build/up riêng profile
> `debug` có thể báo thiếu service. Luôn dùng `--profile app --profile debug`.

### 3.4 Chạy local

AI Node Service:

```bash
DW_DEBUG__ENABLED=true \
DW_DEBUG__CAPTURE_IO=true \
DW_DEBUG__API_TOKEN=debug-token \
DW_LLM__BASE_URL=http://127.0.0.1:8001/v1 \
DW_MCP__BASE_URL=http://127.0.0.1:8002 \
DW_ARTIFACTS__BASE_DIR=$PWD/example/artifacts \
  uv run ai-node-service serve \
    --config example/dw.yaml \
    --package sample_dw.main:create_package \
    --host 127.0.0.1 --port 8010
```

Debugger:

```bash
AI_NODE_URL=http://127.0.0.1:8010 \
AI_DEBUG_TOKEN=debug-token \
FLOWABLE_URL=http://127.0.0.1:8080/flowable-rest/service \
  uv run uvicorn dw_debugger.app:app --port 8100
```

Mở <http://localhost:8100>.

### 3.5 Cảnh báo bảo mật

`DW_DEBUG__CAPTURE_IO=true` có thể lưu business payload trong bảng
`dw_trace_events`. Chỉ bật trong môi trường local/trusted. Không public debugger
hoặc debug endpoint ra Internet.

Nếu cần bảo vệ UI/API debugger, đặt:

```text
DEBUGGER_API_TOKEN=<token>
```

Mở UI bằng `http://debugger:8100/?token=<token>`.

---

## 4. Giao diện Debugger

### 4.1 Search fields

| Field | Dùng khi |
|---|---|
| `AI execution_id` | Biết execution ID từ API/Flowable/script |
| `Flowable process_instance_id` | Biết process ID từ Flowable |
| `Flowable businessKey` | Sample dùng `execution_id` làm business key |
| `limit` | Số execution gần đây ở sidebar |

Bấm **Trace**.

### 4.2 Recent AI Executions

Sidebar gọi `/api/ai/executions`. Click một execution để load nhanh.

Nếu AI Service chưa bật debug, danh sách vẫn có thể hiển thị metadata; trace/state
sẽ báo lỗi.

### 4.3 Summary

Các card:

- **AI status**: `RUNNING`, `WAITING_EXTERNAL`, `WAITING_HUMAN`, `COMPLETED`, ...
- **Graph**
- **Attempts**
- **Flowable**: process name/id hoặc `not loaded`

### 4.4 AI Trace tab

Timeline nhóm theo `attempt_id`.

Mỗi event hiển thị:

- status badge: `ok`, `error`, `suspended`, `cancelled`
- event type: `graph.start`, `node.start`, `node.end`, `node.error`, ...
- `node_id`
- duration
- timestamp
- error code nếu có

Click `input` / `output` để xem JSON.

Event quan trọng:

| Event | Ý nghĩa |
|---|---|
| `graph.start` | Attempt bắt đầu; input là invocation input hoặc resume payload |
| `node.start` | Node bắt đầu |
| `node.end` | Node thành công; có output |
| `node.error` | Node lỗi; có error_code và input |
| `graph.end` | Graph hoàn tất; có final output |
| `graph.error` | Graph lỗi business/technical |
| `graph.suspend` | Graph suspend; có suspension receipt |
| `graph.cancelled` | Execution bị cancel |

### 4.5 AI State tab

Gọi:

```text
GET /v1/debug/executions/{execution_id}/state
```

Hiển thị:

- `values`: LangGraph state hiện tại
- `next`: node tiếp theo (nếu đang dừng)
- `interrupts`: interrupt payload
- `metadata`
- `checkpoint_id`

Đây là dữ liệu checkpoint read-only. Không sửa state từ debugger.

### 4.6 Flowable tab

Hiển thị:

- Process instance
- Source: runtime/history
- Activities: activityId, name, type, start/end/duration
- Tasks: task id, name, assignee, end time
- Variables: name, type, value

Debugger tự chuyển sang history khi process đã kết thúc.

### 4.7 Raw tab

Toàn bộ response `case` dưới dạng JSON, tiện copy vào issue hoặc so sánh.

---

## 5. Quy trình debug theo tình huống

### 5.1 Tìm execution từ Flowable

1. Mở Flowable tab hoặc nhập `process_instance_id`.
2. Bấm Trace.
3. Debugger lấy process, activities, variables.
4. Nếu process có `businessKey = execution_id`, nhập execution ID để xem AI trace.
5. Nếu execution được trigger bởi Flowable, metadata AI thường có:
   `flowable_process_instance_id`.

Kiểm tra nhanh bằng API:

```bash
curl -s -H 'x-debug-token: debug-token' \
  "http://localhost:8000/v1/debug/executions/<execution_id>/trace" | jq
```

### 5.2 Debug một Node lỗi

1. Mở AI Trace.
2. Tìm event `node.error`.
3. Xem:
   - `node_id`
   - `error_code`
   - `input`
   - `duration`
4. Mở AI State để xem `next` và state tại thời điểm dừng.
5. Nếu lỗi là business error:
   - `graph.error` metadata có `business_error: true`
   - execution/error code tương ứng BPMN mapping.
6. Nếu lỗi technical:
   - kiểm tra `error_code`, `retryable` metadata
   - đối chiếu Flowable activity/task và attempt.
7. Nếu input/output bị cắt:
   - tăng `DW_DEBUG__MAX_PAYLOAD_CHARS`
   - chạy execution mới (trace cũ không tự đầy lên).

### 5.3 Debug suspension / HITL

1. Trace có `graph.suspend`.
2. Xem output suspensions: correlation id, event type, expiry.
3. AI State có `interrupts` và `next`.
4. Flowable tab có human task tương ứng (nếu BPMN tạo task).
5. Gửi event/HITL decision.
6. Reload debugger:
   - attempt mới xuất hiện;
   - `attempt_count` tăng;
   - trace mới có node resume và `graph.end`.

Nếu event không resume:

- kiểm tra execution status;
- kiểm tra correlation id/event type;
- xem mock workspace **Event deliveries**;
- kiểm tra HMAC secret;
- xem log AI Node Service.

### 5.4 Debug product advisor

Trace mong đợi:

```text
classify-need
  -> search-catalog
  -> select-product
  -> judge-recommendation
      -> (refine lần 2 nếu judge fail)
  -> send-recommendation
  -> wait-for-reason (suspend)
  -> analyze-reason
  -> final-judge
  -> finalize-advisor
```

Kiểm tra:

- `judge-recommendation` output có `passed`, `score`, `rationale`.
- Nếu `refinement_attempts > 0`, trace có lần `select-product` thứ hai.
- `send-recommendation` output có message id/correlation.
- Sau khi reply trong mock chat, attempt mới có `analyze-reason` và
  `final-judge`.
- Output cuối có `pre_judgement`, `final_judgement`, `reason_analysis`.

Nếu refinement loop không đúng:

- xem judge score/passed;
- xem `refinement_attempts` trong output;
- xem input của `select-product` có `judge_feedback` không.

### 5.5 Debug order support + RAG

Trace mong đợi:

```text
lookup-customer
  -> retrieve-knowledge
  -> answer-rag
  -> send-support-answer
  -> finalize-support
```

Kiểm tra:

- `lookup-customer.output` có customer + orders đúng không.
- `retrieve-knowledge.output` có chunks/citations nào.
- `answer-rag.output` có answer, citations, confidence, facts_used.
- `send-support-answer.output` có message id/correlation.
- Output cuối `retrieved_chunks` có khớp với citations không.

Lưu ý: trace có child span cho LLM (`llm.*`) và MCP (`mcp.tool.*`).
DB/KB call bên trong MCP vẫn nên kiểm tra trực tiếp:

```bash
curl -s http://localhost:8004/api/customers/cust-1
curl -s http://localhost:8004/api/customers/cust-1/orders
curl -s "http://localhost:8005/api/search?q=return%20warranty&top_k=3"
```

### 5.6 Debug Flowable resume

Flowable tab sẽ thể hiện:

```text
start
 -> reviewAi
 -> humanReviewTask
 -> resumeAi
 -> completedEnd
```

AI Trace sẽ có 2 attempt:

- Attempt 1: graph chạy đến suspend.
- Attempt 2 (Flowable-triggered): resume, hoàn tất.

Kiểm tra:

- cùng `execution_id`;
- `attempt_id` khác nhau;
- Flowable variables có `ai_status`, `execution_id`, `correlation_id`;
- AI execution `resume_mode=flowable`, `last_trigger=flowable`.

Nếu worker không nhận job:

- Flowable 7.1 dùng `external_job`, không phải `fetchAndLock`;
- BPMN topic phải là `dw-ai`;
- BPMN phải được deploy (`scripts/flowable_demo.py`);
- xem log `flowable-worker`.

### 5.7 Debug event inbox / delivery

Debugger hiện tập trung vào AI trace + Flowable. Event inbox/delivery có thể xem:

- Mock workspace UI tab **Event deliveries** (chat/email);
- AI execution metadata (`/v1/executions`);
- DB `dw_event_inbox` nếu cần điều tra sâu.

Kiểm tra nhanh:

```bash
curl -s http://localhost:8003/api/deliveries | jq
```

### 5.8 So sánh hai execution

1. Load execution A.
2. Copy JSON ở Raw tab.
3. Load execution B.
4. So sánh:
   - `selection` / `judgement` / `citations`;
   - node timeline;
   - attempt count;
   - Flowable activities.

Đây là cách kiểm chứng prompt/resource/model change hoặc regression.

---

## 6. API reference cho debug

### 6.1 AI Node Service debug endpoints

Tất cả yêu cầu `x-debug-token` nếu `DW_DEBUG__API_TOKEN` được cấu hình.

```http
GET /v1/debug/executions?limit=50
GET /v1/debug/executions/{execution_id}/trace?limit=2000
GET /v1/debug/executions/{execution_id}/state
```

Ví dụ `trace` response:

```json
{
  "execution": { "execution_id": "exec-1", "status": "COMPLETED" },
  "attempts": [{ "attempt_id": "attempt-1", "status": "COMPLETED" }],
  "events": [
    {
      "execution_id": "exec-1",
      "attempt_id": "attempt-1",
      "graph_id": "order-support",
      "node_id": "answer-rag",
      "event_type": "node.end",
      "status": "ok",
      "duration_ms": 42.5,
      "timestamp": "2026-12-03T00:00:00Z",
      "input": { "...": "..." },
      "output": { "answer": "...", "citations": ["..."] }
    }
  ]
}
```

### 6.2 Debugger backend endpoints

```http
GET  /healthz
GET  /api/config
GET  /api/ai/executions?limit=20
GET  /api/ai/executions/{execution_id}
GET  /api/debug/case?execution_id=...
GET  /api/debug/case?process_instance_id=...
GET  /api/debug/case?business_key=...
GET  /api/flowable/process-instances?business_key=...
```

Ví dụ:

```bash
curl -s "http://localhost:8100/api/debug/case?execution_id=exec-order-1" | jq
```

Kết quả gồm:

- `ai.execution`
- `ai.attempts`
- `ai.events`
- `ai.state`
- `flowable.process`
- `flowable.activities`
- `flowable.tasks`
- `flowable.variables`
- `errors`

---

## 7. Trace data và giới hạn

### 7.1 Bảng dữ liệu

Trace lưu trong bảng `dw_trace_events` (Postgres) hoặc in-memory store (test):

```text
id, execution_id, attempt_id, graph_id, node_id,
event_type, status, timestamp, duration_ms,
input, output, metadata, error_code
```

### 7.2 Redaction/truncation

- Sensitive keys bị thay bằng `<redacted>`.
- String dài bị giới hạn theo `DW_DEBUG__MAX_PAYLOAD_CHARS`.
- Payload quá lớn được thay bằng `{_truncated: true, preview: ...}`.

### 7.3 Giới hạn hiện tại

- Trace có graph/node và child span cho LLM/MCP; DB/KB call bên trong MCP chưa
  được tách thành trace event riêng.
- `dw_trace_events` có retention qua `DW_DEBUG__RETENTION_DAYS` và recovery
  cleanup.
- UI/API debugger có thể bảo vệ bằng `DEBUGGER_API_TOKEN`.
- Debugger vẫn read-only với Flowable: chưa có retry/complete/cancel.
- Chưa có replay/compare tự động.
- Các giới hạn còn lại nằm trong `docs/TECH_DEBT.md` (`TD-34`).

---

## 8. Troubleshooting

| Triệu chứng | Nguyên nhân | Cách xử lý |
|---|---|---|
| Debugger 404 khi lấy trace | `DW_DEBUG__ENABLED=false` | Restart service với `DW_DEBUG_ENABLED=true` |
| Debugger 401 | Token không khớp | `AI_DEBUG_TOKEN` = `DW_DEBUG_API_TOKEN`; nếu bật UI auth, kiểm tra `DEBUGGER_API_TOKEN` |
| Không có `node.start/end` | Chưa bật trace hoặc execution cũ | Force recreate service, chạy execution mới |
| Có node event nhưng không có input/output | `capture_io=false` | Bật `DW_DEBUG_CAPTURE_IO=true`, chạy lại |
| Input/output bị cắt | Payload vượt giới hạn | Tăng `DW_DEBUG__MAX_PAYLOAD_CHARS` |
| AI State lỗi | Graph chưa load/checkpoint lỗi | Kiểm tra `/readyz`, log service |
| Flowable tab trống | Flowable chưa chạy / sai business key | Start profile flowable; dùng đúng process id/businessKey |
| Flowable variables rỗng | Process đã kết thúc, chưa fallback history | Debugger tự fallback; kiểm tra Flowable history |
| Worker không nhận job | Sai protocol/topic | Flowable 7.1 dùng `external_job`, topic `dw-ai` |
| Debugger build lỗi thiếu service | Profile dependency | Dùng `--profile app --profile debug` |
| Debugger container unhealthy | Port/healthcheck | `docker compose logs dw-debugger` |

---

## 9. Checklist debug một case

```text
[ ] Xác định execution_id / process_instance_id / businessKey
[ ] Kiểm tra AI status + attempt_count
[ ] Xem AI Trace theo từng attempt
[ ] Mở input/output của node nghi vấn
[ ] Xem AI State (values/interrupts/next)
[ ] Xem Flowable activities + tasks + variables
[ ] Đối chiếu event/correlation nếu suspended
[ ] Kiểm tra external mock DB/KB nếu là node RAG
[ ] So sánh output với expected/golden dataset
[ ] Ghi lại execution_id + trace JSON vào issue
[ ] Tắt debug capture sau khi điều tra xong
```

---

## 10. Lệnh nhanh

```bash
# Bật debug + chạy debugger
DW_DEBUG_ENABLED=true \
DW_DEBUG_CAPTURE_IO=true \
DW_DEBUG_API_TOKEN=debug-token \
  docker compose --profile app --profile debug up -d --build --force-recreate \
  ai-node-service dw-debugger

# Flowable (nếu cần)
docker compose --profile flowable up -d flowable flowable-worker

# Mở UI
open http://localhost:8100

# Trace API trực tiếp
curl -s -H 'x-debug-token: debug-token' \
  http://localhost:8000/v1/debug/executions/<execution_id>/trace | jq

# State
curl -s -H 'x-debug-token: debug-token' \
  http://localhost:8000/v1/debug/executions/<execution_id>/state | jq

# Case tổng hợp AI + Flowable
curl -s "http://localhost:8100/api/debug/case?execution_id=<execution_id>" | jq
```

---

## 11. Tài liệu liên quan

- `README.md` — tổng quan repo và quick start.
- `docs/guides/run-guide.md` — chạy tất cả scenario.
- `docs/guides/all-in-one-testing-guide.md` — test matrix/acceptance all-in-one.
- `tools/dw-debugger/README.md` — README của tool.
- `docs/operations/runbook.md` — vận hành/recovery.
- `docs/TECH_DEBT.md` — `TD-34` và các giới hạn debugger.
