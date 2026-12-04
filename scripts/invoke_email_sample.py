# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Invoke the sample email-followup Graph through the HTTP service."""

from __future__ import annotations

import argparse
import json
import uuid

import httpx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--to", default="demo@example.test")
    parser.add_argument("--subject", default="Please confirm your availability")
    parser.add_argument("--message", default="Can you confirm the meeting tomorrow?")
    parser.add_argument("--execution-id", default=f"exec-email-{uuid.uuid4()}")
    args = parser.parse_args()

    response = httpx.post(
        f"{args.url}/v1/invocations",
        json={
            "graph_id": "email-followup",
            "execution_id": args.execution_id,
            "input": {
                "to": args.to,
                "subject": args.subject,
                "message": args.message,
            },
        },
        timeout=120,
    )
    print(response.status_code, json.dumps(response.json(), indent=2))
    body = response.json()
    if body.get("suspensions"):
        print(
            "\nOpen http://localhost:8003 (Email tab) and reply to the thread. "
            f"Correlation id: {body['suspensions'][0]['correlation_id']}"
        )
    return 0 if response.status_code == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
