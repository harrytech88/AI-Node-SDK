# Run guide — DW AI Node SDK sample

Hướng dẫn copy/paste để chạy toàn bộ hệ thống bằng Docker hoặc local, kèm các
scenario đã triển khai. README là tổng quan; file này là runbook thực hành.

## 0. Thành phần và port

| Thành phần | Port | Vai trò |
|---|---:|---|
| `ai-node-service` | 8000 | AI Node Service API + event ingress |
| `mock-llm` | 8001 | OpenAI-compatible mock LLM |
| `mock-mcp` | 8002 | Tool gateway có allowlist (`catalog.search`, `db.*`, `kb.search`, chat/email) |
| `mock-workspace` | 8003 | Chat web app + email inbox, gửi event đã ký |
| `mock-business-db` | 8004 | External business DB mock: customers/orders/inventory |
| `mock-knowledge` | 8005 | Knowledge base chunks + keyword retrieval + citations |
| Dw Debugger | 8100 | Web app trace AI nodes + Flowable (debug profile) |
| Flowable REST | 8080 | Flowable 7.1 external job API |
| Postgres | 5432 hoặc host port cấu hình | DW ledger + LangGraph checkpoints + Flowable DB |

Mock DB **không liên quan** tới DW ledger/checkpoint/Flowable; nó mô phỏng một hệ
thống nghiệp vụ bên ngoài.

---

## 1. Chạy bằng Docker Compose

### 1.0 All-in-one stack

Một lệnh chạy toàn bộ: Postgres, tất cả mock services, external DB, KB, AI Node
Service, Flowable + worker và debugger.

```bash
cd DW-AI-NODE-SDK
POSTGRES_PORT=55432 \
  docker compose -f docker-compose.all.yml up -d --build
```

Không cần `--profile`; file này đã gồm mọi service và bật debug tracing.

Kiểm tra:

```bash
docker compose -f docker-compose.all.yml ps
curl -s http://localhost:8000/readyz
curl -s http://localhost:8100/healthz
```

Mở:
- Debugger: <http://localhost:8100>
- Chat/email: <http://localhost:8003>
- AI service: <http://localhost:8000>

Reset:

```bash
docker compose -f docker-compose.all.yml down -v
```

Các mục dưới dùng profile-based `docker-compose.yml` nếu cần chạy từng phần.

Test matrix/acceptance checklist đầy đủ:
[`docs/guides/all-in-one-testing-guide.md`](all-in-one-testing-guide.md).

### 1.1 Khởi động

```bash
cd DW-AI-NODE-SDK
cp .env.example .env

# Nếu 5432 đang bận, set trong .env:
# POSTGRES_PORT=55432

docker compose --profile app up -d --build \
  postgres mock-llm mock-mcp mock-workspace \
  mock-business-db mock-knowledge ai-node-service
```

Kiểm tra:

```bash
docker compose ps
curl -s http://localhost:8000/readyz
# {"ready":true,...,"checkpoint_backend":"postgres","store":true}

curl -s http://localhost:8003/healthz
curl -s http://localhost:8004/healthz
curl -s http://localhost:8005/healthz
```

Mở UI: **<http://localhost:8003>**.

Nếu đổi `POSTGRES_PORT`, chỉ host port thay đổi; service trong compose vẫn dùng
`postgres:5432`.

### 1.2 Scenario 1 — Document review

```bash
uv run python scripts/invoke_sample.py \
  --url http://localhost:8000 \
  --document-id doc-1 \
  --execution-id exec-demo-1
```

Kết quả mong đợi:

- `status=completed`
- output có `approved`, `risk_score`, `decision`, `report_artifact`
- envelope `artifacts` có `file://generated/...`

### 1.3 Scenario 2 — HITL (human approve / edit)

```bash
RESP=$(curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"document-review",
    "execution_id":"exec-hitl-1",
    "input":{
      "document_id":"doc-hitl",
      "review_mode":"strict",
      "requires_human":true
    },
    "artifacts":[{"uri":"file://inputs/high-risk-contract.txt"}]
  }')
echo "$RESP"
CORR=$(echo "$RESP" | python3 -c 'import json,sys;print(json.load(sys.stdin)["suspensions"][0]["correlation_id"])')
echo "correlation=$CORR"
```

Gửi quyết định:

```bash
uv run python scripts/send_event.py \
  --url http://localhost:8000 \
  --correlation-id "$CORR" \
  --event-type human.decision \
  --decision approved \
  --text "Approved with edits" \
  --payload '{"decision":"approved","edited_summary":"Approved after human review"}'
```

Kiểm tra:

```bash
curl -s http://localhost:8000/v1/executions/exec-hitl-1
```

### 1.4 Scenario 3 — Chat follow-up + event resume

```bash
curl -s -X POST http://localhost:8000/v1/invocations \
  -H 'content-type: application/json' \
  -d '{
    "graph_id":"employee-followup",
    "execution_id":"exec-chat-ui-1",
    "input":{"employee_id":"emp-ui","message":"Please confirm your availability"}
  }'
```

Mở **Chat** tại <http://localhost:8003>, chọn thread mới, trả lời. UI sẽ hiện
delivery `delivered`; execution chuyển `COMPLETED`.

Nếu muốn gửi event bằng script thay vì UI:

```bash
uv run python scripts/send_event.py \
  --url http://localhost:8000 \
  --correlation-id thread-... \
  --text "Confirmed"
```

### 1.5 Scenario 4 — Email inbox

```bash
uv run python scripts/invoke_email_sample.py \
  --url http://localhost:8000 \
  --execution-id exec-email-ui-1 \
  --to demo@example.test \
  --subject "Please confirm" \
  --message "Can you confirm tomorrow?"
```

Mở tab **Email** tại <http://localhost:8003>, trả lời thread. Event
`email.reply.received` sẽ resume Graph.

### 1.6 Scenario 5 — Agentic product advisor + AI-as-Judge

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

Flow:

```text
classify need
  -> catalog.search
  -> select product (reasoning)
  -> AI judge
       -> optional 1 refinement loop
  -> chat recommendation
  -> suspend
  -> customer replies with reason
  -> analyze reason
  -> final AI judge
```

Mở tab **Chat**, reply ví dụ:

```text
Budget matters most; I want the lowest price.
```

Output cuối có `need`, `selection`, `pre_judgement`, `refinement_attempts`,
`reason_analysis`, `final_judgement`.

### 1.7 Scenario 6 — External DB + Knowledge Base/RAG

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

Flow:

```text
db.customer.get + db.orders.list   (external business DB)
  -> kb.search                     (knowledge base retrieval)
  -> LLM answer with citations     (RAG)
  -> send answer in mock chat
  -> validated output
```

Output có `customer`, `orders`, `answer`, `citations`, `confidence`,
`facts_used`, `retrieved_chunks`. Câu trả lời cũng xuất hiện trong mock chat.

Kiểm tra trực tiếp mock services:

```bash
curl -s http://localhost:8004/api/customers/cust-1
curl -s http://localhost:8004/api/customers/cust-1/orders
curl -s -X POST http://localhost:8004/api/inventory/query \
  -H 'content-type: application/json' \
  -d '{"product_ids":["laptop-pro","phone-pro"]}'

curl -s "http://localhost:8005/api/search?q=return%20warranty&top_k=3"
curl -s http://localhost:8005/api/documents
```

### 1.8 Scenario 7 — Flowable 7.1 BPMN

```bash
docker compose --profile flowable up -d flowable flowable-worker
uv run python scripts/flowable_demo.py
```

Script sẽ:

1. deploy `deploy/flowable/processes/dw-ai-demo.bpmn20.xml`;
2. start process;
3. chờ AI suspend;
4. complete BPMN human task với `flowable_resume=true`, `resume_decision=approved`;
5. xác nhận external job thứ hai resume cùng `execution_id` (`attempt_count=2`).

Flowable dev credentials: `rest-admin` / `test`.

### 1.9 Scenario 8 — Debug Web App

Debugger là tool độc lập tại `tools/dw-debugger/`, **không** thuộc DW package và
không nằm trong image AI Node Service. Nó đọc AI trace/state + Flowable process.

Hướng dẫn debug chi tiết: [`docs/guides/debugging-guide.md`](debugging-guide.md).

Bật trace và chạy debugger:

```bash
DW_DEBUG_ENABLED=true \
DW_DEBUG_CAPTURE_IO=true \
DW_DEBUG_API_TOKEN=debug-token \
  docker compose --profile app --profile debug up -d --build --force-recreate \
  ai-node-service dw-debugger
```

Mở **<http://localhost:8100>**.

Sau khi invoke một Graph bất kỳ, nhập `execution_id` vào ô AI execution, hoặc nhập
Flowable `process_instance_id` / `businessKey`, rồi bấm **Trace**.

Debugger hiển thị:

- AI execution status, graph, attempts;
- timeline theo attempt, từng node với status/duration;
- input/output JSON của node (nếu `capture_io=true`);
- LangGraph checkpoint state;
- Flowable activities, tasks, variables;
- lỗi kết nối AI/Flowable.

Debug endpoints của AI Node Service:

```bash
curl -s -H 'x-debug-token: debug-token' \
  http://localhost:8000/v1/debug/executions/<execution_id>/trace
curl -s -H 'x-debug-token: debug-token' \
  http://localhost:8000/v1/debug/executions/<execution_id>/state
```

Lưu ý:

- Mặc định `DW_DEBUG_ENABLED=false` → không ghi trace, debug endpoints trả 404.
- `DW_DEBUG_CAPTURE_IO=true` sẽ lưu input/output; secret keys bị redact và payload
  bị giới hạn bởi `DW_DEBUG__MAX_PAYLOAD_CHARS`.
- Nếu đặt `DW_DEBUG_API_TOKEN`, mọi debug request phải có `x-debug-token`.
- Debugger là công cụ local/trusted network; không public.

---

## 2. Chạy local (không Docker cho app)

### 2.1 Chuẩn bị

```bash
uv sync --all-packages

# Lưu ý: mỗi lệnh dưới đây chạy ở một terminal riêng.
```

### 2.2 Terminal 1 — mock LLM

```bash
uv run uvicorn mock_llm.app:app --port 8001
```

### 2.3 Terminal 2 — mock MCP gateway

```bash
MOCK_WORKSPACE_URL=http://127.0.0.1:8003 \
MOCK_DB_URL=http://127.0.0.1:8004 \
MOCK_KB_URL=http://127.0.0.1:8005 \
  uv run uvicorn mock_mcp.app:app --port 8002
```

### 2.4 Terminal 3 — mock chat/email workspace

```bash
AI_NODE_URL=http://127.0.0.1:8010 \
DW_EVENT_SECRET=demo-event-secret \
  uv run uvicorn mock_workspace.app:app --port 8003
```

### 2.5 Terminal 4 — external DB

```bash
uv run uvicorn mock_business_db.app:app --port 8004
```

### 2.6 Terminal 5 — knowledge base

```bash
uv run uvicorn mock_knowledge.app:app --port 8005
```

### 2.7 Terminal 6 — AI Node Service

```bash
DW_LLM__BASE_URL=http://127.0.0.1:8001/v1 \
DW_MCP__BASE_URL=http://127.0.0.1:8002 \
DW_ARTIFACTS__BASE_DIR=$PWD/example/artifacts \
  uv run ai-node-service serve \
    --config example/dw.yaml \
    --package sample_dw.main:create_package \
    --host 127.0.0.1 --port 8010
```

Service local mặc định dùng in-memory checkpoint/ledger. Dùng Postgres nếu muốn
test restart/durability:

```bash
POSTGRES_PORT=55432 docker compose up -d postgres
export DW_DATABASE__DSN=postgresql://dw:dw@127.0.0.1:55432/dw
export DW_CHECKPOINT__BACKEND=postgres
export DW_CHECKPOINT__DSN=$DW_DATABASE__DSN
# chạy lại terminal 6
```

### 2.8 Real integration options (optional)

Artifact HTTP/S3 presigned:

```bash
DW_ARTIFACTS__PROVIDER=http \
DW_ARTIFACTS__HTTP_BASE_URL=https://objects.example.test/bucket \
DW_ARTIFACTS__HTTP_TOKEN=$OBJECT_STORE_TOKEN \
DW_ARTIFACTS__ALLOWED_URI_PREFIXES='["https://objects.example.test/bucket/"]' \
  uv run ai-node-service serve ...
```

MCP Streamable HTTP:

```bash
DW_MCP__TRANSPORT=mcp_streamable_http \
DW_MCP__BASE_URL=https://mcp.example.test/mcp \
DW_MCP__ALLOWED_TOOLS='["compliance.lookup"]' \
  uv run ai-node-service serve ...
```

Async webhook callback:

```bash
DW_RUNTIME__ASYNC_WEBHOOK_ENABLED=true \
DW_RUNTIME__ASYNC_WEBHOOK_ALLOWLIST='["https://hooks.example.test/"]' \
  uv run ai-node-service serve ...
```

### 2.9 Terminal 7 — DW Debugger (optional)

```bash
AI_NODE_URL=http://127.0.0.1:8010 \
AI_DEBUG_TOKEN=debug-token \
FLOWABLE_URL=http://127.0.0.1:8080/flowable-rest/service \
  uv run uvicorn dw_debugger.app:app --port 8100
```

Mở <http://localhost:8100>.

Lưu ý local service chạy port **8010**; mock workspace phải trỏ
`AI_NODE_URL=http://127.0.0.1:8010`. Các script mặc định dùng port 8000, truyền
`--url http://127.0.0.1:8010` khi cần.

---

## 3. Multi-replica / chaos validation

Với all-in-one đang chạy:

```bash
uv run python scripts/chaos_all_in_one.py --concurrency 12
```

Script kiểm tra:

- nhiều invocation đồng thời,
- suspend → restart `ai-node-service` → event resume,
- duplicate event không resume lần hai.

HA overlay (2 API replicas + 2 Flowable workers):

```bash
docker compose -f docker-compose.all.yml -f docker-compose.ha.yml up -d --build
uv run python scripts/ha_smoke.py
```

Script HA kiểm tra concurrent claim, resume chéo replica, duplicate event,
pod kill và PostgreSQL restart. Replica B ở `http://localhost:8010`.

Xem metrics:

```bash
curl -s http://localhost:8000/metrics
```

Alert rules/dashboard mẫu:

```text
deploy/observability/prometheus-rules.yml
deploy/observability/grafana-dashboard.json
```

## 4. Test và evaluation

```bash
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests tools/create-dw/tests -q
uv run ruff check ai-node-sdk example mockup-services scripts tools
uv run mypy ai-node-sdk/src --ignore-missing-imports

# Postgres integration test
DW_TEST_POSTGRES_DSN=postgresql://dw:dw@127.0.0.1:55432/dw \
  uv run pytest ai-node-sdk/tests/test_postgres_store.py -q

# Offline evaluation
uv run ai-node-service eval \
  --config example/dw.yaml \
  --graph failure-demo \
  --dataset example/tests/datasets/failure_demo.jsonl > baseline.json

# Per-node golden dataset
uv run ai-node-service eval-node \
  --node-target sample_dw.nodes.failure:FailureNode \
  --dataset /tmp/node_cases.jsonl \
  --config example/dw.yaml

# Node UT offline (không cần service/LLM/MCP thật): xem docs/guides/unit-testing-nodes.md

# Regression comparison (exit 1 on regression)
uv run ai-node-service eval-compare \
  --baseline baseline.json \
  --candidate candidate.json \
  --max-regressions 0
```

Quy trình release: xem `docs/RELEASE.md`.

`AIJudge` dùng cho offline hoặc explicit Graph node:

```python
from dw_sdk.evaluation import AIJudge
judge = AIJudge(llm, rubric="...", pass_score=7)
verdict = await judge.judge(subject, criteria=criteria)
```

---

## 5. API nhanh

Async invocation (Graph dài):

```bash
curl -s -X POST 'http://localhost:8000/v1/invocations?mode=async' \
  -H 'content-type: application/json' \
  -d '{"graph_id":"failure-demo","execution_id":"async-demo","input":{"mode":"success"}}'

# Poll
curl -s http://localhost:8000/v1/executions/async-demo
```

```bash
# package / graph info
curl -s http://localhost:8000/v1/package

# execution
curl -s http://localhost:8000/v1/executions/exec-demo-1

# list
curl -s "http://localhost:8000/v1/executions?limit=20"

# cancel
curl -s -X POST http://localhost:8000/v1/executions/<id>/cancel
```

Resume trực tiếp không qua event:

```bash
curl -s -X POST http://localhost:8000/v1/invocations/<execution_id>/resume \
  -H 'content-type: application/json' \
  -d '{
    "execution_id":"<execution_id>",
    "graph_id":"employee-followup",
    "resume_mode":"flowable",
    "event":{"type":"teams.message.received","payload":{"text":"Manual resume"}}
  }'
```

Event ingress dùng HMAC:

```bash
DW_EVENT_SECRET=demo-event-secret \
  uv run python scripts/send_event.py --correlation-id thread-... --text "Reply"
```

---

## 6. Reset / cleanup

```bash
# Dừng app stack nhưng giữ volume
docker compose --profile app --profile flowable down

# Reset sạch DB + artifacts + Flowable
docker compose --profile app --profile flowable down -v
```

---

## 7. Troubleshooting

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| `/readyz` 503 | Postgres/DSN/checkpoint lỗi hoặc event secret thiếu | `docker compose logs ai-node-service`; kiểm tra `DW_DATABASE__DSN`, `DW_CHECKPOINT__DSN`, `DW_EVENTS__SECRET` |
| Event trả 401 | HMAC secret không khớp | Đặt cùng `DW_EVENT_SECRET` cho workspace/script và service |
| Mock chat không có outbound message | `mock-mcp` thiếu `MOCK_WORKSPACE_URL` hoặc workspace chưa lên | Set env, restart `mock-mcp`; kiểm tra `mock-workspace/healthz` |
| `order-support` lỗi `TOOL_ERROR` | mock DB/KB chưa chạy hoặc thiếu `MOCK_DB_URL`/`MOCK_KB_URL` | Kiểm tra port 8004/8005 và env của mock-mcp |
| Product advisor không có chat thread | Invoke fail trước khi send, hoặc MCP mirror lỗi | Xem execution error; kiểm tra mock-mcp logs |
| `Correlation is already waiting` | Hai execution dùng cùng correlation/thread/subject | Dùng execution/thread mới; MCP mock đã dùng idempotency key để tránh |
| Flowable worker 500 / không nhận task | Sai protocol hoặc BPMN chưa deploy | Flowable 7.1 dùng `external_job`; deploy BPMN bằng `flowable_demo.py` |
| Flowable worker không thấy job | Topic sai | BPMN dùng topic `dw-ai`; cấu hình `DW_FLOWABLE__TOPIC` |
| Port đã bị chiếm | Postgres/mocks local đang chạy | Dùng `POSTGRES_PORT`, `MOCK_*_PORT` trong `.env` hoặc stop process cũ |
| Artifact `PermissionError` trong Docker | Bind mount không cho user container ghi | Compose dùng named volume `artifacts-data`; không đổi sang bind mount ghi |
| Local service không gọi được workspace | Workspace trỏ port 8000 trong khi service local port 8010 | `AI_NODE_URL=http://127.0.0.1:8010` |
| Postgres host port conflict | 5432 đang dùng | `POSTGRES_PORT=55432`; DSN nội bộ compose không đổi |
| Debugger 404 khi lấy trace | AI service chưa bật `DW_DEBUG__ENABLED` | Restart service với debug env |
| Debugger 401 | Sai `x-debug-token` | Đặt `AI_DEBUG_TOKEN` bằng `DW_DEBUG_API_TOKEN` |
| Debugger không có input/output | `capture_io=false` | Bật `DW_DEBUG_CAPTURE_IO=true` và chạy execution mới |
| Flowable tab không có dữ liệu | Flowable chưa chạy hoặc sai businessKey/process id | Start Flowable profile; kiểm tra process id/business key |

Nếu cần dữ liệu sạch: `docker compose ... down -v` rồi up lại.
