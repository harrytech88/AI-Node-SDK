# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Tests for mock external business DB and knowledge base services."""

from __future__ import annotations

import httpx
from mock_business_db.app import app as db_app
from mock_knowledge.app import app as kb_app


async def test_external_db_customer_orders_and_inventory():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=db_app), base_url="http://db"
    ) as client:
        health = await client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["customers"] == 2

        customer = await client.get("/api/customers/cust-1")
        assert customer.status_code == 200
        assert customer.json()["tier"] == "gold"

        orders = await client.get("/api/customers/cust-1/orders")
        assert orders.status_code == 200
        assert orders.json()["orders"][0]["order_id"] == "ord-1001"

        inventory = await client.post(
            "/api/inventory/query", json={"product_ids": ["laptop-pro", "phone-pro"]}
        )
        assert inventory.status_code == 200
        items = inventory.json()["items"]
        assert {item["product_id"] for item in items} == {"laptop-pro", "phone-pro"}
        assert next(item for item in items if item["product_id"] == "phone-pro")["stock"] == 0


async def test_external_db_unknown_customer_is_safe():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=db_app), base_url="http://db"
    ) as client:
        response = await client.get("/api/customers/does-not-exist")
        assert response.status_code == 404
        assert response.json()["detail"] == "customer_not_found"


async def test_knowledge_search_returns_relevant_chunks_with_citations():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=kb_app), base_url="http://kb"
    ) as client:
        response = await client.get("/api/search", params={"q": "return policy refund", "top_k": 3})
        assert response.status_code == 200
        chunks = response.json()["chunks"]
        assert chunks
        assert chunks[0]["doc_id"] == "returns-policy"
        assert chunks[0]["citation"] == "returns-policy#kb-returns-1"
        assert chunks[0]["score"] > 0
        assert response.json()["retrieval"] == "hash-vector+lexical-hybrid"

        warranty = await client.get("/api/search", params={"q": "warranty carebook", "top_k": 2})
        assert warranty.status_code == 200
        assert any("warranty" in item["doc_id"] for item in warranty.json()["chunks"])

        fuzzy = await client.get("/api/search", params={"q": "accidental damage", "top_k": 1})
        assert fuzzy.json()["chunks"][0]["doc_id"] == "warranty-policy"


async def test_knowledge_documents_are_listed():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=kb_app), base_url="http://kb"
    ) as client:
        response = await client.get("/api/documents")
        assert response.status_code == 200
        documents = response.json()["documents"]
        assert any(item["doc_id"] == "returns-policy" for item in documents)
        assert all(item["chunks"] for item in documents)
