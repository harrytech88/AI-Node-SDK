# All-in-One Test Guide — DW AI Node SDK

**Mục đích:** hướng dẫn test end-to-end toàn bộ stack bằng `docker-compose.all.yml`.  
**Phạm vi:** AI Node Service, 6 sample Graphs, chat/email, external DB, knowledge base/RAG, Flowable và DW Debugger.  
**Cập nhật:** 2026-12-24.

Tài liệu này độc lập với run guide. Dùng khi cần verify một build, kiểm tra regression,
hoặc demo toàn bộ năng lực của repo.

---

## 1. Thành phần sẽ được test

| Service | Port | Vai trò |
|---|---:|---|
| `ai-node-service` | 8000 | Graph execution + event ingress |
| `mock-llm` | 8001 | OpenAI-compatible mock LLM |
| `mock-mcp` | 8002 | Tool gateway |
| `mock-workspace` | 8003 | Chat web app + email inbox |
| `mock-business-db` | 8004 | External business DB |
| `mock-knowledge` | 8005 | Knowledge base / RAG |
| Flowable | 8080 | BPMN external job API |
| DW Debugger | 8100 | AI trace + Flowable trace |
| Postgres | 5432/55432 | DW ledger + LangGraph checkpoint + Flowable DB |

Debug tracing trong all-in-one được bật sẵn:

```text
DW_DEBUG__ENABLED=true
DW_DEBUG__CAPTURE_IO=true
DW_DEBUG__API_TOKEN=debug-token
DW_EVENTS__SECRET=demo-event-secret
```

---

## 2. Chuẩn bị

### 2.1 Yêu cầu

- Docker Engine + Docker Compose v2.
- Repo đã được clone.
- Port `8000–8005`, `8080`, `8100` đang trống.
- Nếu port `5432` bận, dùng `POSTGRES_PORT=55432`.

### 2.2 Biến môi trường

```bash
cd DW-AI-NODE-SDK
cp .env.example .env
```

Nếu cần đổi port, sửa `.env` hoặc export trực tiếp trước khi chạy.

### 2.3 Reset sạch trước khi test

```bash
docker compose -f docker-compose.all.yml down -v
```

Lệnh này xoá:

- Postgres volume
- artifacts volume
- network

Sau đó stack sẽ khởi động lại từ trạng thái sạch.

---

## 3. Khởi động all-in-one

```bash
POSTGRES_PORT=55432 \
  docker compose -f docker-compose.all.yml up -d --build
```

Nếu `5432` trống:

```bash
docker compose -f docker-compose.all.yml up -d --build
```

Chờ khoảng 30–60 giây cho Flowable và AI Node Service ready.

---

## 4. Smoke test hạ tầng

### 4.1 Kiểm tra container

```bash
docker compose -f docker-compose.all.yml ps
```

Kỳ vọng:

- `postgres`: healthy
- `mock-*`: healthy
- `flowable`: healthy
- `ai-node-service`: healthy
- `dw-debugger`: healthy
- `flowable-worker`: Up (không có HTTP healthcheck)

### 4.2 Kiểm tra endpoint

```bash
curl -fsS http://localhost:8000/readyz
curl -fsS http://localhost:8003/healthz
curl -fsS http://localhost:8004/healthz
curl -fsS http://localhost:8005/healthz
curl -fsS http://localhost:8100/healthz
```

Kỳ vọng:

```json
{"ready":true,...,"checkpoint_backend":"postgres","store":true}
```

### 4.3 Kiểm tra package và Graph

```bash
curl -s http://localhost:8000/v1/package | python3 -m json.tool
```

Kỳ vọng có 7 Graph:

```text
document-review
employee-followup
email-followup
product-advisor
order-support
process-memory
failure-demo
```

### 4.4 Kiểm tra Flowable

```bash
curl -s -u rest-admin:test \
  http://localhost:8080/flowable-rest/service/management/engine
```

Kỳ vọng: `200` và thông tin engine.

---

## 5. Test 1 — Graph cơ bản

Graph: `failure-demo`  
Mục đích: chứng minh invocation contract và output validation.

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"failure-demo",
    "execution_id":"test-basic-1",
    "input":{"mode":"success"}
  }'
```

Kỳ vọng:

- HTTP `200`
- `status=completed`
- `output.ok=true`
- `output.mode=success`

Kiểm tra execution:

```bash
curl -s http://localhost:8000/v1/executions/test-basic-1 \
  | python3 -m json.tool
```

---

## 6. Test 2 — Document review + artifact

Graph: `document-review`  
Mục đích: LLM structured output, MCP tool, artifact read/write.

```bash
uv run python scripts/invoke_sample.py \
  --url http://localhost:8000 \
  --document-id test-doc-1 \
  --execution-id test-doc-1
```

Kỳ vọng:

- `status=completed`
- `output.approved` là boolean
- `output.risk_score` có giá trị
- `output.report_artifact.uri` bắt đầu bằng `file://generated/`
- envelope `artifacts` có ít nhất 1 phần tử

Kiểm tra artifact tồn tại trong container:

```bash
docker exec dw-ai-node-all-ai-node-service-1 \
  ls -l /app/example/artifacts/generated
```

---

## 7. Test 3 — HITL

Graph: `document-review`  
Mục đích: suspend, chờ human decision, resume.

### 7.1 Tạo suspension

```bash
RESP=$(curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"document-review",
    "execution_id":"test-hitl-1",
    "input":{
      "document_id":"test-hitl-doc",
      "review_mode":"strict",
      "requires_human":true
    },
    "artifacts":[
      {"uri":"file://inputs/high-risk-contract.txt"}
    ]
  }')

echo "$RESP" | python3 -m json.tool
```

Kỳ vọng:

- `status=suspended`
- `suspensions[0].mode=human`
- `suspensions[0].event_type=human.decision`

Lấy correlation ID:

```bash
CORR=$(echo "$RESP" | python3 -c \
  'import json,sys; print(json.load(sys.stdin)["suspensions"][0]["correlation_id"])')
echo "$CORR"
```

### 7.2 Gửi human decision

```bash
uv run python scripts/send_event.py \
  --url http://localhost:8000 \
  --correlation-id "$CORR" \
  --event-type human.decision \
  --decision approved \
  --payload '{"decision":"approved","edited_summary":"Approved during all-in-one test"}'
```

Kỳ vọng:

- HTTP `200`
- `outcome=dispatched`
- `result.status=completed`
- execution có `attempt_count=2`

Kiểm tra:

```bash
curl -s http://localhost:8000/v1/executions/test-hitl-1 \
  | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print(d["status"], d["attempt_count"])'
```

---

## 8. Test 4 — Chat follow-up + event resume

Graph: `employee-followup`  
Mục đích: MCP outbound chat, durable suspend, event-triggered resume.

### 8.1 Start Graph

```bash
RESP=$(curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"employee-followup",
    "execution_id":"test-chat-1",
    "input":{
      "employee_id":"all-in-one-emp",
      "message":"Please confirm your availability"
    }
  }')

echo "$RESP" | python3 -m json.tool
CORR=$(echo "$RESP" | python3 -c \
  'import json,sys; print(json.load(sys.stdin)["suspensions"][0]["correlation_id"])')
```

Kỳ vọng:

- `status=suspended`
- `event_type=teams.message.received`
- message xuất hiện trong mock chat

### 8.2 Reply qua UI

Mở:

```text
http://localhost:8003
```

Vào tab **Chat**, chọn thread tương ứng, nhập reply và bấm **Send reply → event**.

Kỳ vọng:

- Event deliveries hiện `delivered`
- execution chuyển `COMPLETED`
- `attempt_count=2`

### 8.3 Hoặc reply bằng API

```bash
curl -s -X POST "http://localhost:8003/api/chat/threads/$CORR/reply" \
  -H 'content-type: application/json' \
  -d '{"text":"Confirmed by API","sender":"all-in-one-emp"}'
```

Kiểm tra:

```bash
curl -s http://localhost:8000/v1/executions/test-chat-1 \
  | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print(d["status"], d["attempt_count"], d["final_output"]["reply_text"])'
```

---

## 9. Test 5 — Email follow-up

Graph: `email-followup`  
Mục đích: email tool, inbox reply, event resume.

```bash
uv run python scripts/invoke_email_sample.py \
  --url http://localhost:8000 \
  --execution-id test-email-1 \
  --to demo@example.test \
  --subject "All-in-one test" \
  --message "Please reply to this email"
```

Kỳ vọng:

- `status=suspended`
- email xuất hiện trong tab **Email** tại `http://localhost:8003`
- event type `email.reply.received`

Reply qua UI hoặc API:

```bash
CORR=$(curl -s http://localhost:8000/v1/executions/test-email-1 \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["correlation_id"])')

curl -s -X POST "http://localhost:8003/api/email/threads/$CORR/reply" \
  -H 'content-type: application/json' \
  -d '{"body":"Email reply from test","sender":"demo@example.test"}'
```

Kiểm tra:

```bash
curl -s http://localhost:8000/v1/executions/test-email-1 \
  | python3 -m json.tool
```

---

## 10. Test 6 — Agentic Product Advisor

Graph: `product-advisor`  
Mục đích: classification, tool use, reasoning, AI-as-Judge, refinement, chat.

```bash
RESP=$(curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"product-advisor",
    "execution_id":"test-advisor-1",
    "input":{
      "customer_id":"cust-test",
      "message":"I need an affordable laptop for work; budget matters",
      "budget":900
    }
  }')

echo "$RESP" | python3 -m json.tool
CORR=$(echo "$RESP" | python3 -c \
  'import json,sys; print(json.load(sys.stdin)["suspensions"][0]["correlation_id"])')
```

Reply trong tab **Chat** hoặc:

```bash
curl -s -X POST "http://localhost:8003/api/chat/threads/$CORR/reply" \
  -H 'content-type: application/json' \
  -d '{"text":"Budget matters most","sender":"cust-test"}'
```

Kỳ vọng output:

- `status=completed`
- `selection.product_id` là một sản phẩm hợp lệ
- `pre_judgement.score` có giá trị
- `final_judgement.score` có giá trị
- `reason_analysis.primary_reason=budget`
- `refinement_attempts` là 0 hoặc 1

Kiểm tra:

```bash
curl -s http://localhost:8000/v1/executions/test-advisor-1 \
  | python3 -c '
import json,sys
d=json.load(sys.stdin)
o=d["final_output"]
print(d["status"], o["selection"]["product_id"], o["final_judgement"]["score"], o["refinement_attempts"])
'
```

---

## 11. Test 7 — External DB + KB/RAG

Graph: `order-support`  
Mục đích: external DB lookup + knowledge base retrieval + citations + chat answer.

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"order-support",
    "execution_id":"test-order-1",
    "input":{
      "customer_id":"cust-1",
      "question":"Can I return my laptop and what warranty do I have?"
    }
  }'
```

Kỳ vọng output:

- `status=completed`
- `customer.customer_id=cust-1`
- `orders` có ít nhất 1 order
- `answer` không rỗng
- `citations` có ít nhất 1 citation
- `retrieved_chunks` có chunk tương ứng

Kiểm tra external services trực tiếp:

```bash
curl -s http://localhost:8004/api/customers/cust-1
curl -s http://localhost:8004/api/customers/cust-1/orders
curl -s "http://localhost:8005/api/search?q=return%20warranty&top_k=3"
```

Kiểm tra output:

```bash
curl -s http://localhost:8000/v1/executions/test-order-1 \
  | python3 -c '
import json,sys
o=json.load(sys.stdin)["final_output"]
print(o["answer"][:80])
print(o["citations"])
print(len(o["retrieved_chunks"]))
'
```

---

## 12. Test 8 — Flowable end-to-end

Mục đích: Flowable tạo external job → AI suspend → human task → Flowable resume.

```bash
uv run python scripts/flowable_demo.py
```

Kỳ vọng script output:

- process start
- `AI suspended: WAITING_HUMAN`
- complete human task
- execution `COMPLETED`
- `attempt_count=2`
- `resume_mode=flowable`

Lấy execution ID trong output và kiểm tra:

```bash
curl -s http://localhost:8000/v1/executions/<execution_id> \
  | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print(d["status"], d["attempt_count"], d["resume_mode"])'
```

Kiểm tra Flowable:

```bash
curl -s -u rest-admin:test \
  "http://localhost:8080/flowable-rest/service/history/historic-activity-instances?processInstanceId=<processId>&size=100" \
  | python3 -m json.tool
```

Kỳ vọng có các activity:

```text
start → reviewAi → humanReviewTask → resumeAi → completedEnd
```

---

## 13. Test 9 — DW Debugger

Mục đích: xác nhận AI trace + state + Flowable trace.

### 13.1 Kiểm tra AI trace

```bash
curl -s -H 'x-debug-token: debug-token' \
  http://localhost:8000/v1/debug/executions/test-order-1/trace \
  | python3 -m json.tool
```

Kỳ vọng có events:

- `graph.start`
- `node.start` / `node.end` cho `lookup-customer`, `retrieve-knowledge`, `answer-rag`
- `graph.end`

### 13.2 Kiểm tra AI state

```bash
curl -s -H 'x-debug-token: debug-token' \
  http://localhost:8000/v1/debug/executions/test-order-1/state \
  | python3 -m json.tool
```

Kỳ vọng có `values`, `next`, `interrupts`.

### 13.3 Kiểm tra debugger case

```bash
curl -s "http://localhost:8100/api/debug/case?execution_id=test-order-1" \
  | python3 -m json.tool
```

Kỳ vọng:

- `ai.execution`
- `ai.events`
- `ai.state`
- `flowable` (nếu execution có Flowable process)
- `errors` rỗng

### 13.4 UI

Mở:

```text
http://localhost:8100
```

Nhập `test-order-1` hoặc execution ID của Flowable demo, kiểm tra các tab:

- AI Trace
- AI State
- Flowable
- Raw

---

## 14. Test 10 — Restart durability

Mục đích: suspended execution sống sót qua restart.

```bash
RESP=$(curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"employee-followup",
    "execution_id":"test-restart-1",
    "input":{"employee_id":"restart-emp","message":"Restart test"}
  }')

CORR=$(echo "$RESP" | python3 -c \
  'import json,sys; print(json.load(sys.stdin)["suspensions"][0]["correlation_id"])')
```

Restart AI Node Service:

```bash
docker compose -f docker-compose.all.yml restart ai-node-service
sleep 10
curl -fsS http://localhost:8000/readyz
```

Gửi event sau restart:

```bash
uv run python scripts/send_event.py \
  --url http://localhost:8000 \
  --correlation-id "$CORR" \
  --text "Resumed after restart"
```

Kỳ vọng:

```bash
curl -s http://localhost:8000/v1/executions/test-restart-1 \
  | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print(d["status"], d["attempt_count"])'
```

Kết quả:

```text
COMPLETED 2
```

Đồng thời Flowable worker cũng phải reconnect và tiếp tục poll job.

---

## 14.1 Test 11 — HA multi-replica / pod kill / DB restart

Mục đích: chứng minh hai replica API dùng chung ledger/checkpoint vẫn đúng khi
tranh chấp, resume chéo replica, pod bị kill và PostgreSQL restart.

Khởi động HA overlay:

```bash
docker compose -f docker-compose.all.yml -f docker-compose.ha.yml up -d --build
```

Chạy smoke:

```bash
uv run python scripts/ha_smoke.py
```

Kỳ vọng:

```text
concurrent claim: completed once, attempt_count=1
cross-replica resume: completed, duplicate event rejected
pod kill: execution survived and completed on replica A
db restart: both replicas reconnected, execution completed
HA smoke: PASS
```

Các điểm cần kiểm tra:

- replica A `:8000` và replica B `:8010` cùng `readyz` 200;
- một execution chỉ có `attempt_count=1` khi invoke đồng thời;
- event gửi qua replica A resume được execution treo ở replica B;
- kill replica B sau suspend không làm mất execution;
- stop/start Postgres thì cả hai replica tự reconnect (checkpoint pool).

---

## 14.2 Test 12 — Async invocation

Mục đích: Graph dài không giữ HTTP connection; API trả 202 và execution chạy qua
durable async worker.

```bash
curl -s -X POST 'http://localhost:8000/v1/invocations?mode=async' \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"failure-demo",
    "execution_id":"test-async-1",
    "input":{"mode":"success"}
  }'

sleep 2
curl -s http://localhost:8000/v1/executions/test-async-1
```

Kỳ vọng:

```text
HTTP 202 {"status":"accepted","current_status":"PENDING",...}
execution status = COMPLETED
```

---

## 15. Test matrix

| # | Test | Graph / Service | Expected |
|---|---|---|---|
| 1 | Health | all | ready/healthy |
| 2 | Basic invocation | `failure-demo` | completed |
| 3 | Document review | `document-review` | completed + artifact |
| 4 | HITL | `document-review` | suspend → event → completed, attempt 2 |
| 5 | Chat resume | `employee-followup` | suspend → chat reply → completed |
| 6 | Email resume | `email-followup` | suspend → email reply → completed |
| 7 | Product advisor | `product-advisor` | suspend → reason → completed + judge |
| 8 | Order support | `order-support` | completed + DB facts + citations |
| 9 | Flowable | Flowable + worker | completed, attempt 2, resume_mode flowable |
| 10 | Debugger | `dw-debugger` | AI trace + state + Flowable |
| 11 | Restart | service restart | suspended execution survives |
| 12 | Duplicate event | event ingress | duplicate, no second resume |
| 13 | HA multi-replica | API A/B + Postgres | single claim, cross-replica resume, pod kill, DB restart |
| 14 | Async invocation | `?mode=async` | 202 accepted, durable worker completes |

---

## 16. Kiểm tra log và lỗi

### 16.1 Log all services

```bash
docker compose -f docker-compose.all.yml logs --tail=200
```

### 16.2 Log theo service

```bash
docker compose -f docker-compose.all.yml logs -f ai-node-service
docker compose -f docker-compose.all.yml logs -f flowable-worker
docker compose -f docker-compose.all.yml logs -f dw-debugger
```

### 16.3 Tìm lỗi

```bash
docker compose -f docker-compose.all.yml logs 2>&1 \
  | grep -iE 'error|traceback|exception|failed' \
  | tail -50
```

Lưu ý: log `uvicorn.error` là tên logger, không nhất thiết là lỗi.

---

## 17. Checkout nhanh bằng DB

Nếu cần kiểm tra execution/correlation trực tiếp trong Postgres:

```bash
docker compose -f docker-compose.all.yml exec postgres \
  psql -U dw -d dw -c \
  "SELECT execution_id, graph_id, status, attempt_count, error_code FROM dw_executions ORDER BY created_at DESC LIMIT 20;"
```

Trace:

```bash
docker compose -f docker-compose.all.yml exec postgres \
  psql -U dw -d dw -c \
  "SELECT execution_id, attempt_id, node_id, event_type, status FROM dw_trace_events ORDER BY id DESC LIMIT 30;"
```

Event inbox:

```bash
docker compose -f docker-compose.all.yml exec postgres \
  psql -U dw -d dw -c \
  "SELECT event_id, correlation_id, event_type, status, attempts FROM dw_event_inbox ORDER BY received_at DESC LIMIT 20;"
```

---

## 18. Dừng và reset

```bash
# Dừng, giữ dữ liệu
docker compose -f docker-compose.all.yml down

# Dừng và xoá toàn bộ DB/artifacts
docker compose -f docker-compose.all.yml down -v
```

---

## 19. Troubleshooting

| Vấn đề | Cách xử lý |
|---|---|
| Port bận | Đổi `POSTGRES_PORT`, `AI_NODE_PORT`, `MOCK_*_PORT`, `DEBUGGER_PORT` trong `.env` |
| AI service exited | `docker compose ... logs ai-node-service`; kiểm tra Postgres/DSN |
| `readyz` 503 | Chờ service khởi động; kiểm tra mock DB/KB và Postgres |
| Flowable không healthy | Chờ 30–60s; kiểm tra log Flowable |
| Flowable worker không nhận job | Kiểm tra topic `dw-ai`, flowable health, BPMN đã deploy |
| Chat không có outbound message | Kiểm tra `MOCK_WORKSPACE_URL` của mock-mcp |
| Order support lỗi `TOOL_ERROR` | Kiểm tra `mock-business-db`/`mock-knowledge` health |
| Debugger 404/401 | Bật `DW_DEBUG__ENABLED`, kiểm tra `DW_DEBUG_API_TOKEN` |
| Volume lỗi `file exists` | `docker compose ... down -v` rồi up lại |
| HITL event 401 | `DW_EVENT_SECRET` phải khớp giữa mock workspace/script và AI service |

---

## 20. Tiêu chí pass

Một build được coi là pass all-in-one khi:

- 10 service healthy/up.
- 7 Graph invoke được.
- HITL suspend/resume thành công.
- Chat và email resume thành công.
- Product advisor có AI judge + reason analysis.
- Order support có DB facts + citations.
- Flowable end-to-end attempt 2.
- Debugger đọc được AI trace/state + Flowable.
- Restart service không mất suspended execution.
- `pytest` pass:

```bash
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests tools/create-dw/tests -q
```

Kỳ vọng hiện tại:

```text
245 passed, 23 skipped
```
