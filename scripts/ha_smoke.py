# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Multi-replica, duplicate-event and pod-kill smoke test for the HA stack.

Run against:

    docker compose -f docker-compose.all.yml -f docker-compose.ha.yml up -d --build
    python scripts/ha_smoke.py

The script validates:
  1. two API replicas share one ledger and one attempt claim;
  2. a suspension created on replica B can be resumed through replica A;
  3. a duplicate event is not dispatched twice;
  4. killing replica B after suspension does not lose the execution.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import subprocess
import sys
import uuid
from datetime import UTC, datetime

import httpx

DEFAULT_SECRET = "demo-event-secret"
COMPOSE = ("docker", "compose", "-f", "docker-compose.all.yml", "-f", "docker-compose.ha.yml")


def signed_event(correlation_id: str, text: str, event_id: str, secret: str) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "event_id": event_id,
            "correlation_id": correlation_id,
            "event_type": "teams.message.received",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"text": text},
            "source": "ha-smoke",
        }
    ).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"content-type": "application/json", "x-dw-signature": signature}


async def wait_ready(client: httpx.AsyncClient, base: str, timeout: float = 180.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        try:
            response = await client.get(f"{base}/readyz")
            if response.status_code == 200 and response.json().get("ready"):
                return
        except httpx.HTTPError:
            pass
        await asyncio.sleep(2)
    raise RuntimeError(f"{base} did not become ready")


async def invoke(client: httpx.AsyncClient, base: str, payload: dict) -> httpx.Response:
    return await client.post(f"{base}/v1/invocations", json=payload)


async def execution(client: httpx.AsyncClient, base: str, execution_id: str) -> dict:
    response = await client.get(f"{base}/v1/executions/{execution_id}")
    response.raise_for_status()
    return response.json()


async def send_event(
    client: httpx.AsyncClient,
    base: str,
    correlation_id: str,
    text: str,
    secret: str,
) -> dict:
    body, headers = signed_event(correlation_id, text, f"ha-event-{uuid.uuid4()}", secret)
    response = await client.post(f"{base}/v1/events", content=body, headers=headers)
    response.raise_for_status()
    return response.json()


async def check_concurrent_claim(client: httpx.AsyncClient, base_a: str, base_b: str) -> None:
    execution_id = f"ha-race-{uuid.uuid4().hex[:10]}"
    payload = {
        "graph_id": "failure-demo",
        "execution_id": execution_id,
        "input": {"mode": "success"},
    }
    responses = await asyncio.gather(
        invoke(client, base_a, payload),
        invoke(client, base_b, payload),
        return_exceptions=True,
    )
    failures = [item for item in responses if isinstance(item, Exception)]
    if failures:
        raise RuntimeError(f"concurrent invocation raised: {failures!r}")
    statuses = [item.status_code for item in responses]
    if not any(200 <= status < 300 for status in statuses):
        raise RuntimeError(f"both replicas rejected the invocation: {statuses}")
    record = await execution(client, base_a, execution_id)
    if record["status"] != "COMPLETED" or record["attempt_count"] != 1:
        raise RuntimeError(f"unexpected claim result: {record}")
    print("concurrent claim: completed once, attempt_count=1")


async def check_cross_replica_resume(
    client: httpx.AsyncClient, base_a: str, base_b: str, secret: str
) -> None:
    execution_id = f"ha-resume-{uuid.uuid4().hex[:10]}"
    response = await invoke(
        client,
        base_b,
        {
            "graph_id": "employee-followup",
            "execution_id": execution_id,
            "input": {"employee_id": "ha-emp", "message": "Ping"},
        },
    )
    response.raise_for_status()
    suspended = response.json()
    if suspended.get("status") != "suspended":
        raise RuntimeError(f"expected suspension, got {suspended}")
    correlation = suspended["suspensions"][0]["correlation_id"]

    first = await send_event(client, base_a, correlation, "cross replica", secret)
    second = await send_event(client, base_a, correlation, "cross replica", secret)
    if first.get("outcome") not in {"dispatched", "pending"}:
        raise RuntimeError(f"first event was not accepted: {first}")
    if second.get("outcome") != "duplicate":
        raise RuntimeError(f"duplicate event was not rejected: {second}")
    record = await execution(client, base_a, execution_id)
    if record["status"] != "COMPLETED" or record["attempt_count"] != 2:
        raise RuntimeError(f"cross-replica resume failed: {record}")
    print("cross-replica resume: completed, duplicate event rejected")


async def check_pod_kill(
    client: httpx.AsyncClient, base_a: str, base_b: str, secret: str, *, skip: bool
) -> None:
    if skip:
        print("pod kill: skipped")
        return
    execution_id = f"ha-kill-{uuid.uuid4().hex[:10]}"
    response = await invoke(
        client,
        base_b,
        {
            "graph_id": "employee-followup",
            "execution_id": execution_id,
            "input": {"employee_id": "ha-kill-emp", "message": "Ping before kill"},
        },
    )
    response.raise_for_status()
    suspended = response.json()
    if suspended.get("status") != "suspended":
        raise RuntimeError(f"expected suspension before kill, got {suspended}")
    correlation = suspended["suspensions"][0]["correlation_id"]

    subprocess.run([*COMPOSE, "kill", "ai-node-service-b"], check=True)
    try:
        result = await send_event(client, base_a, correlation, "after kill", secret)
        if result.get("outcome") not in {"dispatched", "pending"}:
            raise RuntimeError(f"event after kill was not accepted: {result}")
        record = await execution(client, base_a, execution_id)
        if record["status"] != "COMPLETED":
            raise RuntimeError(f"execution did not survive pod kill: {record}")
        print("pod kill: execution survived and completed on replica A")
    finally:
        subprocess.run([*COMPOSE, "start", "ai-node-service-b"], check=True)
        await wait_ready(client, base_b)


async def check_db_restart(
    client: httpx.AsyncClient, base_a: str, base_b: str, *, skip: bool
) -> None:
    if skip:
        print("db restart: skipped")
        return
    container = subprocess.run(
        [*COMPOSE, "ps", "-q", "postgres"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not container:
        raise RuntimeError("postgres container was not found")
    subprocess.run(["docker", "stop", container], check=True, capture_output=True)
    await asyncio.sleep(3)
    subprocess.run(["docker", "start", container], check=True, capture_output=True)
    await wait_ready(client, base_a, timeout=120)
    await wait_ready(client, base_b, timeout=120)
    execution_id = f"ha-db-restart-{uuid.uuid4().hex[:10]}"
    response = await invoke(
        client,
        base_a,
        {
            "graph_id": "failure-demo",
            "execution_id": execution_id,
            "input": {"mode": "success"},
        },
    )
    response.raise_for_status()
    if response.json().get("status") != "completed":
        raise RuntimeError(f"invocation after DB restart failed: {response.json()}")
    print("db restart: both replicas reconnected, execution completed")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-a", default="http://127.0.0.1:8000")
    parser.add_argument("--base-b", default="http://127.0.0.1:8010")
    parser.add_argument("--secret", default=DEFAULT_SECRET)
    parser.add_argument("--skip-kill", action="store_true")
    parser.add_argument("--skip-db-restart", action="store_true")
    args = parser.parse_args()

    async with httpx.AsyncClient(timeout=120) as client:
        await wait_ready(client, args.base_a)
        await wait_ready(client, args.base_b)
        await check_concurrent_claim(client, args.base_a, args.base_b)
        await check_cross_replica_resume(client, args.base_a, args.base_b, args.secret)
        await check_pod_kill(
            client, args.base_a, args.base_b, args.secret, skip=args.skip_kill
        )
        await check_db_restart(
            client, args.base_a, args.base_b, skip=args.skip_db_restart
        )
    print("HA smoke: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
