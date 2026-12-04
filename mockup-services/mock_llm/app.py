# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Deterministic OpenAI-compatible mock used by the sample DW."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="DW Mock LLM")


class ChatRequest(BaseModel):
    model: str = "dw-mock-model"
    messages: list[dict[str, Any]] = Field(default_factory=list)
    temperature: float | None = None
    max_tokens: int | None = None
    stream: bool = False
    response_format: dict[str, Any] | None = None


def _prompt_text(messages: list[dict[str, Any]]) -> str:
    chunks = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            chunks.extend(
                item.get("text", "")
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            )
    return "\n".join(chunks)


def _analysis(prompt: str) -> dict[str, Any]:
    if "HIGH_RISK" in prompt:
        return {
            "summary": "High-risk procurement agreement with unlimited liability and no termination clause.",
            "risk_score": 91,
            "issues": ["Unlimited liability", "No termination clause", "Unusual data-sharing terms"],
            "recommendation": "reject",
        }
    if "LOW_RISK" in prompt:
        return {
            "summary": "Low-risk service agreement with standard confidentiality and liability terms.",
            "risk_score": 12,
            "issues": [],
            "recommendation": "approve",
        }
    return {
        "summary": "The document has moderate contractual risk and should be reviewed.",
        "risk_score": 55,
        "issues": ["Standard review recommended"],
        "recommendation": "review",
    }


CATALOG = {
    "laptop-budget": {"product_id": "laptop-budget", "name": "BudgetBook 14", "price": 799},
    "laptop-pro": {"product_id": "laptop-pro", "name": "ProBook X", "price": 1499},
    "laptop-support": {"product_id": "laptop-support", "name": "CareBook 15", "price": 1199},
    "phone-budget": {"product_id": "phone-budget", "name": "ValuePhone 5", "price": 399},
    "phone-pro": {"product_id": "phone-pro", "name": "ProPhone 9", "price": 999},
}


def _schema_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        content = message.get("content")
        if isinstance(content, str) and "JSON Schema" in content:
            return content
    return ""


def _classification(prompt: str) -> dict[str, Any]:
    lowered = (_section(prompt, "Customer request") or prompt).lower()
    if "phone" in lowered or "điện thoại" in lowered:
        category = "phone"
    elif "accessory" in lowered or "headphone" in lowered or "tai nghe" in lowered:
        category = "accessory"
    else:
        category = "laptop"
    priorities: list[str] = []
    if any(word in lowered for word in ("budget", "cheap", "affordable", "tiết kiệm", "rẻ")):
        priorities.append("budget")
    if any(word in lowered for word in ("performance", "fast", "powerful", "mạnh", "hiệu năng")):
        priorities.append("performance")
    if any(word in lowered for word in ("support", "warranty", "bảo hành", "hỗ trợ")):
        priorities.append("support")
    if not priorities:
        priorities = ["budget", "performance"]
    return {
        "intent": "product_advice",
        "category": category,
        "priorities": priorities,
        "summary": "Customer needs a product recommendation based on "
        + ", ".join(priorities)
        + ".",
    }


def _section(prompt: str, title: str) -> str:
    match = re.search(
        rf"## {re.escape(title)}\n(.*?)(?=\n## |\nReturn only a valid JSON object|\Z)",
        prompt,
        re.S | re.I,
    )
    return match.group(1).strip() if match else ""


def _product_selection(prompt: str) -> dict[str, Any]:
    lowered = prompt.lower()
    category = "phone" if '"category": "phone"' in lowered else "laptop"
    priorities_match = re.search(r'"priorities"\s*:\s*\[(.*?)\]', prompt, re.S)
    priorities = priorities_match.group(1).lower() if priorities_match else prompt.lower()
    if "support" in priorities:
        chosen = "laptop-support" if category == "laptop" else "phone-budget"
        reason = "Best warranty and support coverage for the stated priority."
    elif "performance" in priorities:
        chosen = "laptop-pro" if category == "laptop" else "phone-pro"
        reason = "Best performance fit for the stated workload."
    else:
        chosen = "laptop-budget" if category == "laptop" else "phone-budget"
        reason = "Lowest price while still meeting the core requirement."
    product_ids = (
        ["laptop-budget", "laptop-pro", "laptop-support"]
        if category == "laptop"
        else ["phone-budget", "phone-pro"]
    )
    ranked = []
    for product_id in product_ids:
        score = 92 if product_id == chosen else (70 if product_id in {"laptop-pro", "phone-pro"} else 62)
        ranked.append(
            {
                "product_id": product_id,
                "score": score,
                "reason": "Matches catalog constraints" if product_id == chosen else "Viable alternative",
            }
        )
    ranked.sort(key=lambda item: item["score"], reverse=True)
    product = CATALOG[chosen]
    return {
        "product_id": product["product_id"],
        "product_name": product["name"],
        "price": product["price"],
        "confidence": 90,
        "rationale": reason,
        "ranked_candidates": ranked,
    }


def _reason_analysis(prompt: str) -> dict[str, Any]:
    lowered = _section(prompt, "Customer reason").lower() or prompt.lower()
    if any(word in lowered for word in ("budget", "cheap", "price", "tiết kiệm", "rẻ")):
        reason = "budget"
    elif any(word in lowered for word in ("support", "warranty", "bảo hành", "hỗ trợ")):
        reason = "support"
    elif any(word in lowered for word in ("performance", "fast", "powerful", "mạnh")):
        reason = "performance"
    else:
        reason = "other"
    sentiment = "positive" if any(word in lowered for word in ("thanks", "good", "cảm ơn", "tốt")) else "neutral"
    return {
        "primary_reason": reason,
        "sentiment": sentiment,
        "summary": f"Customer emphasized {reason} when explaining their choice.",
    }


def _support_answer(prompt: str) -> dict[str, Any]:
    lowered = prompt.lower()
    if "return" in lowered or "refund" in lowered:
        answer = (
            "The order is eligible for the standard return window. Gold customers "
            "receive free return shipping; open the request from the order page."
        )
        citations = ["returns-policy#kb-returns-1", "support-sla#kb-sla-1"]
    elif "warranty" in lowered:
        answer = (
            "The purchased laptop includes the warranty stated in the order record. "
            "CareBook models include three-year on-site business support."
        )
        citations = ["warranty-policy#kb-warranty-1"]
    elif "delivery" in lowered or "shipping" in lowered:
        answer = (
            "Shipped orders normally arrive within 3 to 5 business days; use the "
            "tracking number from the order confirmation."
        )
        citations = ["delivery-faq#kb-delivery-1"]
    else:
        answer = (
            "I checked the customer record and orders. The knowledge base supports "
            "the standard policy answer; no order-specific exception was found."
        )
        citations = ["returns-policy#kb-returns-1"]
    return {
        "answer": answer,
        "citations": citations,
        "confidence": 88,
        "facts_used": ["customer.tier", "orders.status", "retrieved_chunks"],
    }


def _judge() -> dict[str, Any]:
    return {
        "score": 9,
        "passed": True,
        "rationale": "The recommendation is defensible from the catalog and matches the stated priorities.",
        "risks": [],
    }


def _content(request: ChatRequest) -> str:
    prompt = _prompt_text(request.messages)
    schema = _schema_text(request.messages)
    if "risk_score" in schema:
        return json.dumps(_analysis(prompt))
    if "primary_reason" in schema:
        return json.dumps(_reason_analysis(prompt))
    if "ranked_candidates" in schema:
        return json.dumps(_product_selection(prompt))
    if '"passed"' in schema and '"score"' in schema:
        return json.dumps(_judge())
    if '"intent"' in schema and '"priorities"' in schema:
        return json.dumps(_classification(prompt))
    if '"citations"' in schema and '"answer"' in schema:
        return json.dumps(_support_answer(prompt))
    if request.response_format is not None:
        return json.dumps(_analysis(prompt))
    if "follow-up" in prompt.lower() or "employee" in prompt.lower():
        return "A concise follow-up message has been prepared."
    return "Mock LLM response."


def _chunk(content: str, model: str, *, finish: str | None = None) -> str:
    payload = {
        "id": f"chatcmpl-mock-{int(time.time() * 1000)}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": ({} if finish else {"content": content}),
                "finish_reason": finish,
            }
        ],
    }
    return f"data: {json.dumps(payload)}\n\n"


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": "dw-mock-model", "object": "model"}]}


@app.post("/v1/chat/completions")
async def chat_completions(request: ChatRequest):
    content = _content(request)
    completion_id = f"chatcmpl-mock-{int(time.time() * 1000)}"
    if request.stream:
        def generate():
            for index in range(0, len(content), 24):
                yield _chunk(content[index : index + 24], request.model)
            yield _chunk("", request.model, finish="stop")
            yield "data: [DONE]\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    return JSONResponse(
        {
            "id": completion_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": request.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": max(1, len(_prompt_text(request.messages)) // 4),
                "completion_tokens": max(1, len(content) // 4),
                "total_tokens": max(2, (len(_prompt_text(request.messages)) + len(content)) // 4),
            },
        }
    )


@app.post("/eval")
async def evaluation_sink(payload: dict[str, Any]):
    return {"accepted": True, "event_id": payload.get("event_id")}
