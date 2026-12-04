# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Mock Platform MCP tool endpoint with explicit authorization semantics."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

app = FastAPI(title="DW Mock MCP")

_ALLOWED_TOOLS = {
    "compliance.lookup",
    "teams.send_message",
    "email.send",
    "catalog.search",
    "db.customer.get",
    "db.orders.list",
    "db.inventory.get",
    "kb.search",
}

CATALOG = [
    {"product_id": "laptop-budget", "name": "BudgetBook 14", "category": "laptop", "price": 799, "features": ["16GB RAM", "512GB SSD", "1 year warranty"]},
    {"product_id": "laptop-pro", "name": "ProBook X", "category": "laptop", "price": 1499, "features": ["32GB RAM", "1TB SSD", "high-performance CPU"]},
    {"product_id": "laptop-support", "name": "CareBook 15", "category": "laptop", "price": 1199, "features": ["24GB RAM", "3 year on-site support", "business warranty"]},
    {"product_id": "phone-budget", "name": "ValuePhone 5", "category": "phone", "price": 399, "features": ["long battery", "dual SIM", "2 year warranty"]},
    {"product_id": "phone-pro", "name": "ProPhone 9", "category": "phone", "price": 999, "features": ["flagship camera", "fast chip", "premium support"]},
]
_IDEMPOTENCY: dict[str, Any] = {}
_CALLS: list[dict[str, Any]] = []


class ToolInvokeRequest(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None


def _stable_id(prefix: str, value: str) -> str:
    return f"{prefix}-{hashlib.sha256(value.encode()).hexdigest()[:12]}"


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "tools": sorted(_ALLOWED_TOOLS)}


@app.get("/calls")
async def calls():
    return {"calls": _CALLS}


async def _call_mock_service(
    env_name: str, path: str, *, params: dict | None = None, json_body: dict | None = None
) -> dict:
    base_url = os.environ.get(env_name, "").rstrip("/")
    if not base_url:
        raise HTTPException(status_code=503, detail=f"{env_name}_not_configured")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            if json_body is not None:
                response = await client.post(f"{base_url}{path}", json=json_body)
            else:
                response = await client.get(f"{base_url}{path}", params=params)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"{env_name}_unavailable") from exc
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text[:300])
    return response.json()


async def _forward_workspace(path: str, payload: dict) -> None:
    """Best-effort mirror of outbound tools into the mock workspace UI."""
    base_url = os.environ.get("MOCK_WORKSPACE_URL", "").rstrip("/")
    if not base_url:
        return
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(f"{base_url}{path}", json=payload)
    except Exception:
        logger.warning("mock workspace mirror failed", exc_info=True)


@app.post("/v1/tools/{tool}/invoke")
async def invoke(
    tool: str,
    request: ToolInvokeRequest,
    authorization: str | None = Header(default=None),
):
    if tool not in _ALLOWED_TOOLS:
        raise HTTPException(status_code=404, detail="tool_not_found")
    if os.environ.get("MOCK_MCP_REQUIRE_AUTH", "false").lower() == "true":
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="missing_tool_authorization")
    if request.idempotency_key and request.idempotency_key in _IDEMPOTENCY:
        return {"content": _IDEMPOTENCY[request.idempotency_key], "metadata": {"idempotent_replay": True}}
    _CALLS.append({"tool": tool, "arguments": request.arguments, "at": time.time()})
    if tool == "db.customer.get":
        customer_id = str(request.arguments.get("customer_id") or "")
        data = await _call_mock_service(
            "MOCK_DB_URL", f"/api/customers/{customer_id}"
        )
        content = {"customer": data}
    elif tool == "db.orders.list":
        customer_id = str(request.arguments.get("customer_id") or "")
        data = await _call_mock_service(
            "MOCK_DB_URL", f"/api/customers/{customer_id}/orders"
        )
        content = {"orders": data.get("orders", [])}
    elif tool == "db.inventory.get":
        product_ids = [str(item) for item in request.arguments.get("product_ids") or []]
        data = await _call_mock_service(
            "MOCK_DB_URL",
            "/api/inventory/query",
            json_body={"product_ids": product_ids},
        )
        content = {"items": data.get("items", [])}
    elif tool == "kb.search":
        query = str(request.arguments.get("query") or "")
        top_k = int(request.arguments.get("top_k") or 3)
        data = await _call_mock_service(
            "MOCK_KB_URL", "/api/search", params={"q": query, "top_k": top_k}
        )
        content = {"chunks": data.get("chunks", [])}
    elif tool == "catalog.search":
        category = str(request.arguments.get("category") or "unknown")
        priorities = [str(item) for item in request.arguments.get("priorities") or []]
        budget = request.arguments.get("budget")
        candidates = [
            item for item in CATALOG
            if category in {"unknown", "other"} or item["category"] == category
        ]
        if isinstance(budget, (int, float)) and budget > 0:
            candidates = [item for item in candidates if item["price"] <= float(budget)]
        if "support" in priorities:
            candidates.sort(key=lambda item: ("support" not in " ".join(item["features"]), item["price"]))
        elif "performance" in priorities:
            candidates.sort(key=lambda item: (item["price"],))
            candidates.reverse()
        else:
            candidates.sort(key=lambda item: item["price"])
        content = {"category": category, "candidates": candidates}
    elif tool == "compliance.lookup":
        content = {
            "policy": "corporate-v1",
            "result": "pass",
            "document_id": request.arguments.get("document_id"),
            "mode": request.arguments.get("mode", "standard"),
            "notes": ["No sanctions match", "Standard retention applies"],
        }
    elif tool == "teams.send_message":
        employee_id = str(request.arguments.get("employee_id", "unknown"))
        text = str(request.arguments.get("text", ""))
        correlation_key = request.idempotency_key or (employee_id + text)
        thread_id = str(
            request.arguments.get("thread_id")
            or _stable_id("thread", correlation_key)
        )
        namespace = str(request.arguments.get("correlation_namespace") or "")
        correlation_id = f"{namespace}:{thread_id}" if namespace else thread_id
        content = {
            "message_id": _stable_id("msg", correlation_key),
            "thread_id": thread_id,
            "correlation_id": correlation_id,
            "delivered": True,
        }
        await _forward_workspace(
            "/api/chat/messages",
            {
                "thread_id": thread_id,
                "correlation_id": correlation_id,
                "message_id": content["message_id"],
                "employee_id": employee_id,
                "text": text,
                "title": f"Chat with {employee_id}",
            },
        )
    else:
        to = request.arguments.get("to") or ["demo@example.test"]
        recipients = [str(to)] if isinstance(to, str) else [str(item) for item in to]
        subject = str(request.arguments.get("subject") or "Digital Worker message")
        body = str(request.arguments.get("body") or request.arguments.get("text") or "")
        correlation_key = request.idempotency_key or (
            "|".join(recipients) + subject + body
        )
        thread_id = str(
            request.arguments.get("thread_id")
            or _stable_id("email-thread", correlation_key)
        )
        namespace = str(request.arguments.get("correlation_namespace") or "")
        correlation_id = f"{namespace}:{thread_id}" if namespace else thread_id
        content = {
            "email_id": _stable_id("email", correlation_key),
            "thread_id": thread_id,
            "correlation_id": correlation_id,
            "to": recipients,
            "subject": subject,
            "delivered": True,
        }
        await _forward_workspace(
            "/api/email/messages",
            {
                "thread_id": thread_id,
                "correlation_id": correlation_id,
                "email_id": content["email_id"],
                "to": recipients,
                "subject": subject,
                "body": body,
            },
        )
    if request.idempotency_key:
        _IDEMPOTENCY[request.idempotency_key] = content
    return {"content": content, "metadata": {"tool": tool}}
