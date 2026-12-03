# DW Debugger

Standalone debugging and visualisation web app for a Digital Worker. It is **not**
part of the DW package/runtime and is not shipped in the AI Node Service image.

It reads:
- AI Node Service execution metadata and opt-in node/graph trace events;
- LangGraph checkpoint state through the service debug endpoint;
- Flowable runtime/history process instance, activities, tasks and variables.

It never mutates execution state.

Xem hướng dẫn debug đầy đủ tại
[`docs/guides/debugging-guide.md`](../../docs/guides/debugging-guide.md).

## Ports

- Debugger: `http://localhost:8100`
- AI Node Service: `http://localhost:8000`
- Flowable REST: `http://localhost:8080/flowable-rest/service`

## Run with Docker Compose

Debug endpoints on the AI Node Service are opt-in. Recreate the service with debug
enabled and start the debugger profile:

```bash
DW_DEBUG_ENABLED=true \
DW_DEBUG_CAPTURE_IO=true \
DW_DEBUG_API_TOKEN=debug-token \
  docker compose --profile app --profile debug up -d --build --force-recreate \
  ai-node-service dw-debugger
```

Then open <http://localhost:8100> and search by AI `execution_id`, Flowable
`process_instance_id`, or `businessKey`.

If Flowable is used:

```bash
docker compose --profile flowable up -d flowable flowable-worker
```

## Run locally

```bash
# AI service with debug tracing enabled
DW_DEBUG__ENABLED=true \
DW_DEBUG__CAPTURE_IO=true \
DW_DEBUG__API_TOKEN=debug-token \
  uv run ai-node-service serve --config example/dw.yaml ...

# debugger (terminal khác)
AI_NODE_URL=http://127.0.0.1:8010 \
AI_DEBUG_TOKEN=debug-token \
FLOWABLE_URL=http://127.0.0.1:8080/flowable-rest/service \
  uv run uvicorn dw_debugger.app:app --port 8100
```

## Trace semantics

- `DW_DEBUG__ENABLED=false` (default): no trace events are written.
- `DW_DEBUG__CAPTURE_IO=true`: node input/output and graph input/output are stored.
  Sensitive keys are redacted and payloads are bounded by
  `DW_DEBUG__MAX_PAYLOAD_CHARS`.
- Debug endpoints require `x-debug-token` when `DW_DEBUG__API_TOKEN` is set.
- Do not expose this tool or debug endpoints publicly. Debug payloads can contain
  business data.

## Endpoints consumed

AI Node Service:
- `GET /v1/executions`
- `GET /v1/executions/{id}`
- `GET /v1/debug/executions/{id}/trace`
- `GET /v1/debug/executions/{id}/state`

Flowable:
- runtime/history process instances
- historic activity instances
- runtime/historic tasks
- runtime/historic variables
