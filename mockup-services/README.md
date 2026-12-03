# Mockup services

Development-only services used by the sample DW. Everything is in-memory except
the mock chat/email UI state (also in-memory) and is reset on restart.

| Service | Port | Purpose |
|---|---:|---|
| `mock_llm` | 8001 | Deterministic OpenAI-compatible chat/structured output |
| `mock_mcp` | 8002 | Authorized tool gateway (`teams.send_message`, `email.send`, `catalog.search`, `db.*`, `kb.search`) |
| `mock_workspace` | 8003 | Chat web app + email inbox; replies publish signed events |
| `mock_business_db` | 8004 | External operational DB mock (customers, orders, inventory) |
| `mock_knowledge` | 8005 | Knowledge base chunks + keyword search with citations |

## Run locally

```bash
uv run uvicorn mock_llm.app:app --port 8001
MOCK_WORKSPACE_URL=http://127.0.0.1:8003 \
MOCK_DB_URL=http://127.0.0.1:8004 \
MOCK_KB_URL=http://127.0.0.1:8005 \
  uv run uvicorn mock_mcp.app:app --port 8002
DW_EVENT_SECRET=demo-event-secret AI_NODE_URL=http://127.0.0.1:8010 \
  uv run uvicorn mock_workspace.app:app --port 8003
uv run uvicorn mock_business_db.app:app --port 8004
uv run uvicorn mock_knowledge.app:app --port 8005
```

`mock_business_db` is intentionally unrelated to the DW execution ledger,
LangGraph checkpoints, or Flowable. It represents an external business system.

## Notes

- `mock_knowledge` uses keyword overlap and tag bonuses, not embeddings/vector
  search. It is suitable for demoing the RAG pipeline, not retrieval quality.
- All services are unauthenticated except the optional mock MCP bearer-token
  check (`MOCK_MCP_REQUIRE_AUTH=true`).
- See `docs/TECH_DEBT.md` for mock-service limitations.
