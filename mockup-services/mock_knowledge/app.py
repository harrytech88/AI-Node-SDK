# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Mock knowledge base with deterministic keyword retrieval (RAG retrieval layer)."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

from fastapi import FastAPI, Query

app = FastAPI(title="DW Mock Knowledge Base")

CHUNKS = [
    {
        "chunk_id": "kb-returns-1",
        "doc_id": "returns-policy",
        "title": "Return policy",
        "text": "Delivered products can be returned within 30 days if unopened. "
        "Opened devices can be returned within 14 days when they are defective. "
        "Gold customers receive free return shipping.",
        "tags": ["return", "refund", "policy", "gold"],
    },
    {
        "chunk_id": "kb-warranty-1",
        "doc_id": "warranty-policy",
        "title": "Warranty coverage",
        "text": "Laptops include a standard one-year warranty. CareBook business "
        "laptops include three-year on-site support. Accidental damage is not "
        "covered unless the Care+ plan was purchased.",
        "tags": ["warranty", "laptop", "support", "carebook"],
    },
    {
        "chunk_id": "kb-sla-1",
        "doc_id": "support-sla",
        "title": "Support SLA",
        "text": "Gold tier customers receive a first response within 4 business hours. "
        "Standard tier customers receive a first response within one business day. "
        "Escalations are reviewed by the support duty manager.",
        "tags": ["sla", "support", "gold", "escalation"],
    },
    {
        "chunk_id": "kb-buying-1",
        "doc_id": "laptop-buying-guide",
        "title": "Laptop buying guide",
        "text": "Choose BudgetBook 14 for cost-sensitive work, ProBook X for "
        "high-performance engineering workloads, and CareBook 15 when support and "
        "warranty coverage are the priority.",
        "tags": ["laptop", "budget", "performance", "support", "buying"],
    },
    {
        "chunk_id": "kb-finance-1",
        "doc_id": "financing-policy",
        "title": "Financing and payment",
        "text": "Orders above 1000 may use 12-month financing subject to approval. "
        "Standard orders use the configured payment method. Refunds return to the "
        "original payment method.",
        "tags": ["financing", "payment", "refund", "budget"],
    },
    {
        "chunk_id": "kb-delivery-1",
        "doc_id": "delivery-faq",
        "title": "Delivery FAQ",
        "text": "Shipped orders normally arrive within 3 to 5 business days. A tracking "
        "number is available after dispatch. Delivery delays should be escalated to "
        "the logistics desk.",
        "tags": ["delivery", "shipping", "tracking", "order"],
    },
]


DIMENSIONS = 64


def _tokens(text: str) -> Counter[str]:
    return Counter(re.findall(r"[a-z0-9]+", text.lower()))


def _embedding(text: str) -> list[float]:
    """Deterministic hashing vector: token + character-trigram features."""

    vector = [0.0] * DIMENSIONS

    def add(feature: str, weight: float) -> None:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        index = int.from_bytes(digest[:2], "big") % DIMENSIONS
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vector[index] += sign * weight

    for token in _tokens(text):
        add(token, 1.0)
        padded = f" {token} "
        for index in range(len(padded) - 2):
            add(padded[index : index + 3], 0.35)
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _lexical_score(query: str, chunk: dict) -> float:
    query_tokens = _tokens(query)
    if not query_tokens:
        return 0.0
    chunk_tokens = _tokens(
        " ".join(
            [
                chunk["title"],
                chunk["text"],
                " ".join(chunk.get("tags", [])),
            ]
        )
    )
    overlap = sum((query_tokens & chunk_tokens).values())
    tag_bonus = sum(0.5 for tag in chunk.get("tags", []) if tag in query.lower())
    return overlap + tag_bonus


def _score(query: str, chunk: dict) -> float:
    if not _tokens(query):
        return 0.0
    text = " ".join([chunk["title"], chunk["text"], " ".join(chunk.get("tags", []))])
    semantic = _cosine(_embedding(query), _embedding(text))
    return round(max(0.0, semantic) * 10 + _lexical_score(query, chunk), 3)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "documents": len({item["doc_id"] for item in CHUNKS}), "chunks": len(CHUNKS)}


@app.get("/api/documents")
async def list_documents():
    documents: dict[str, dict] = {}
    for chunk in CHUNKS:
        document = documents.setdefault(
            chunk["doc_id"],
            {"doc_id": chunk["doc_id"], "title": chunk["title"], "chunks": []},
        )
        document["chunks"].append(chunk["chunk_id"])
    return {"documents": list(documents.values())}


@app.get("/api/search")
async def search(q: str = Query(min_length=1), top_k: int = 3):
    scored = [
        {
            "chunk_id": chunk["chunk_id"],
            "doc_id": chunk["doc_id"],
            "title": chunk["title"],
            "text": chunk["text"],
            "score": _score(q, chunk),
            "citation": f"{chunk['doc_id']}#{chunk['chunk_id']}",
        }
        for chunk in CHUNKS
    ]
    scored = [item for item in scored if item["score"] > 0]
    scored.sort(key=lambda item: item["score"], reverse=True)
    return {
        "query": q,
        "retrieval": "hash-vector+lexical-hybrid",
        "chunks": scored[: max(1, min(top_k, 10))],
    }
