# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Send an authenticated sample event to the AI Node Service."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import uuid
from datetime import UTC, datetime

import httpx


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--correlation-id", required=True)
    parser.add_argument("--text", default="Approved")
    parser.add_argument("--decision")
    parser.add_argument("--payload", help="Optional JSON object payload; overrides --text")
    parser.add_argument("--event-type", default="teams.message.received")
    parser.add_argument("--url", default=os.environ.get("AI_NODE_URL", "http://localhost:8000"))
    parser.add_argument("--secret", default=os.environ.get("DW_EVENT_SECRET", "demo-event-secret"))
    parser.add_argument("--event-id", default=f"event-{uuid.uuid4()}")
    args = parser.parse_args()

    payload = json.loads(args.payload) if args.payload else {"text": args.text}
    if args.decision:
        payload["decision"] = args.decision
    body = json.dumps(
        {
            "event_id": args.event_id,
            "correlation_id": args.correlation_id,
            "event_type": args.event_type,
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
            "source": "sample-script",
        }
    ).encode()
    response = httpx.post(
        f"{args.url}/v1/events",
        content=body,
        headers={"content-type": "application/json", "x-dw-signature": sign(args.secret, body)},
        timeout=60,
    )
    print(response.status_code, response.text)
    return 0 if response.status_code < 400 else 1


if __name__ == "__main__":
    raise SystemExit(main())
