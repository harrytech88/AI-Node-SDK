# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Mock external business database.

This simulates an operational database owned by another system. It is completely
separate from the DW execution ledger, LangGraph checkpoints and Flowable DB.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="DW Mock Business DB")

CUSTOMERS = {
    "cust-1": {
        "customer_id": "cust-1",
        "name": "Alice Nguyen",
        "email": "alice@example.test",
        "tier": "gold",
        "region": "SG",
        "since": "2023-04-12",
    },
    "cust-2": {
        "customer_id": "cust-2",
        "name": "Bao Tran",
        "email": "bao@example.test",
        "tier": "standard",
        "region": "VN",
        "since": "2025-01-08",
    },
}

ORDERS = {
    "cust-1": [
        {
            "order_id": "ord-1001",
            "customer_id": "cust-1",
            "product_id": "laptop-pro",
            "product_name": "ProBook X",
            "status": "delivered",
            "purchased_at": "2026-11-20",
            "warranty_until": "2027-11-20",
            "total": 1499.0,
        },
        {
            "order_id": "ord-0988",
            "customer_id": "cust-1",
            "product_id": "laptop-support",
            "product_name": "CareBook 15",
            "status": "delivered",
            "purchased_at": "2026-08-02",
            "warranty_until": "2029-08-02",
            "total": 1199.0,
        },
    ],
    "cust-2": [
        {
            "order_id": "ord-1002",
            "customer_id": "cust-2",
            "product_id": "phone-budget",
            "product_name": "ValuePhone 5",
            "status": "shipped",
            "purchased_at": "2026-11-29",
            "warranty_until": "2028-11-29",
            "total": 399.0,
        }
    ],
}

INVENTORY = {
    "laptop-budget": {"product_id": "laptop-budget", "stock": 24, "warehouse": "SG-1", "price": 799.0},
    "laptop-pro": {"product_id": "laptop-pro", "stock": 7, "warehouse": "SG-1", "price": 1499.0},
    "laptop-support": {"product_id": "laptop-support", "stock": 3, "warehouse": "VN-2", "price": 1199.0},
    "phone-budget": {"product_id": "phone-budget", "stock": 40, "warehouse": "VN-2", "price": 399.0},
    "phone-pro": {"product_id": "phone-pro", "stock": 0, "warehouse": "SG-1", "price": 999.0},
}


class InventoryQuery(BaseModel):
    product_ids: list[str] = Field(default_factory=list)


@app.get("/healthz")
async def healthz():
    return {
        "status": "ok",
        "customers": len(CUSTOMERS),
        "orders": sum(len(items) for items in ORDERS.values()),
        "products": len(INVENTORY),
    }


@app.get("/api/customers/{customer_id}")
async def get_customer(customer_id: str):
    customer = CUSTOMERS.get(customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="customer_not_found")
    return customer


@app.get("/api/customers/{customer_id}/orders")
async def list_orders(customer_id: str):
    if customer_id not in CUSTOMERS:
        raise HTTPException(status_code=404, detail="customer_not_found")
    return {"customer_id": customer_id, "orders": ORDERS.get(customer_id, [])}


@app.get("/api/orders/{order_id}")
async def get_order(order_id: str):
    for orders in ORDERS.values():
        for order in orders:
            if order["order_id"] == order_id:
                return order
    raise HTTPException(status_code=404, detail="order_not_found")


@app.post("/api/inventory/query")
async def query_inventory(request: InventoryQuery):
    items = [
        INVENTORY[product_id]
        for product_id in request.product_ids
        if product_id in INVENTORY
    ]
    return {"items": items}


@app.get("/api/inventory/{product_id}")
async def get_inventory(product_id: str):
    item = INVENTORY.get(product_id)
    if item is None:
        raise HTTPException(status_code=404, detail="product_not_found")
    return item
