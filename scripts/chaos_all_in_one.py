# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Manual chaos validation for the all-in-one stack.

Requires:
  docker compose -f docker-compose.all.yml up -d

Checks:
  1. N concurrent invocations complete without unbounded failures.
  2. A suspended execution survives `restart ai-node-service`.
  3. A duplicate event does not resume twice.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import subprocess
import uuid
from datetime import UTC, datetime

import httpx

AI = "http://127.0.0.1:8000"
WORKSPACE = "http://127.0.0.1:8003"
SECRET = "demo-event-secret"


def signed_event(correlation_id: str, text: str, event_id: str) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "event_id": event_id,
            "correlation_id": correlation_id,
            "event_type": "teams.message.received",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"text": text},
            "source": "chaos-script",
        }
    ).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {"content-type": "application/json", "x-dw-signature": signature}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--skip-restart", action="store_true")
    args = parser.parse_args()

    async with httpx.AsyncClient(timeout=120) as client:
        await client.get(f"{AI}/readyz")
        invocations = [
            {
                "graph_id": "failure-demo",
                "execution_id": f"chaos-load-{index}",
                "input": {"mode": "success"},
            }
            for index in range(args.concurrency)
        ]
        responses = await asyncio.gather(
            *(client.post(f"{AI}/v1/invocations", json=item) for item in invocations)
        )
        print("concurrent:", sorted({response.json().get("status") for response in responses}))

        response = await client.post(
            f"{AI}/v1/invocations",
            json={
                "graph_id": "employee-followup",
                "execution_id": "chaos-restart-1",
                "input": {"employee_id": "chaos-emp", "message": "Restart chaos"},
            },
        )
        suspended = response.json()
        if suspended.get("status") != "suspended":
            print("expected suspension, got", suspended.get("status"))
            return 1
        correlation = suspended["suspensions"][0]["correlation_id"]

        if not args.skip_restart:
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    "docker-compose.all.yml",
                    "restart",
                    "ai-node-service",
                ],
                check=True,
            )
            for _ in range(30):
                try:
                    if (await client.get(f"{AI}/readyz")).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(1)

        event_id = f"chaos-event-{uuid.uuid4()}"
        body, headers = signed_event(correlation, "after restart", event_id)
        first = await client.post(f"{AI}/v1/events", content=body, headers=headers)
        second = await client.post(f"{AI}/v1/events", content=body, headers=headers)
        print("event first:", first.json().get("outcome"))
        print("event duplicate:", second.json().get("outcome"))
        execution = (await client.get(f"{AI}/v1/executions/chaos-restart-1")).json()
        print("restart execution:", execution.get("status"), execution.get("attempt_count"))
        return 0 if execution.get("status") == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
