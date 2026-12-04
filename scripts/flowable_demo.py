# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Drive the real Flowable BPMN demo against a running AI Node Service.

Prerequisites:
  docker compose up -d postgres mock-llm mock-mcp
  docker compose --profile app up -d ai-node-service
  docker compose --profile flowable up -d flowable flowable-worker

Then:
  uv run python scripts/flowable_demo.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

FLOWABLE_URL = os.environ.get("FLOWABLE_URL", "http://localhost:8080/flowable-rest/service")
FLOWABLE_AUTH = (
    os.environ.get("FLOWABLE_USERNAME", "rest-admin"),
    os.environ.get("FLOWABLE_PASSWORD", "test"),
)
AI_URL = os.environ.get("AI_NODE_URL", "http://localhost:8000")
BPMN = Path(__file__).parents[1] / "deploy" / "flowable" / "processes" / "dw-ai-demo.bpmn20.xml"


def wait_http(client: httpx.Client, path: str, *, timeout: float = 90.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = client.get(path)
            if response.status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(2)
    raise TimeoutError(f"Flowable did not become ready at {path}")


def deploy(client: httpx.Client) -> None:
    response = client.post(
        "/repository/deployments",
        files={"file": (BPMN.name, BPMN.read_bytes(), "application/xml")},
        data={"deploymentName": f"dw-ai-demo-{int(time.time())}"},
    )
    if response.status_code >= 300:
        raise RuntimeError(f"deployment failed: {response.status_code} {response.text}")


def variable(name: str, value, *, type_: str = "string") -> dict:
    if not isinstance(value, str):
        value = json.dumps(value)
    return {"name": name, "type": type_, "value": value}


def start_process(client: httpx.Client, execution_id: str) -> str:
    body = {
        "processDefinitionKey": "dwAiDemo",
        "businessKey": execution_id,
        "variables": [
            variable("graph_id", "document-review"),
            variable("execution_id", execution_id),
            variable(
                "input",
                {
                    "document_id": "flowable-doc-1",
                    "review_mode": "strict",
                    "requires_human": True,
                },
            ),
            variable("artifacts", [{"uri": "file://inputs/high-risk-contract.txt"}]),
        ],
    }
    response = client.post("/runtime/process-instances", json=body)
    if response.status_code >= 300:
        raise RuntimeError(f"start failed: {response.status_code} {response.text}")
    return response.json()["id"]


def wait_ai_status(ai: httpx.Client, execution_id: str, statuses: set[str], timeout: float = 90.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = ai.get(f"/v1/executions/{execution_id}")
        if response.status_code == 200:
            last = response.json()
            if last["status"] in statuses:
                return last
        time.sleep(1)
    raise TimeoutError(f"AI execution did not reach {statuses}; last={last}")


def wait_user_task(client: httpx.Client, process_instance_id: str, timeout: float = 90.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(
            "/runtime/tasks", params={"processInstanceId": process_instance_id, "name": "Human document review"}
        )
        if response.status_code == 200 and response.json().get("data"):
            return response.json()["data"][0]
        time.sleep(1)
    raise TimeoutError("BPMN human task did not appear")


def complete_user_task(client: httpx.Client, task_id: str) -> None:
    response = client.post(
        f"/runtime/tasks/{task_id}",
        json={
            "action": "complete",
            "variables": [
                variable("flowable_resume", "true"),
                variable("resume_mode", "flowable"),
                variable("resume_decision", "approved"),
            ],
        },
    )
    if response.status_code >= 300:
        raise RuntimeError(f"complete task failed: {response.status_code} {response.text}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", default=f"exec-flowable-{uuid.uuid4()}")
    args = parser.parse_args()
    execution_id = args.execution_id

    with httpx.Client(base_url=FLOWABLE_URL, auth=FLOWABLE_AUTH, timeout=30) as client:
        wait_http(client, "/management/engine")
        deploy(client)
        process_id = start_process(client, execution_id)
        print(f"started process {process_id}, execution {execution_id}")

        suspended = wait_ai_status(httpx.Client(base_url=AI_URL, timeout=30), execution_id, {"WAITING_HUMAN", "WAITING_EXTERNAL"})
        print(f"AI suspended: {suspended['status']}")

        task = wait_user_task(client, process_id)
        print(f"completing human task {task['id']}")
        complete_user_task(client, task["id"])

    with httpx.Client(base_url=AI_URL, timeout=30) as ai:
        completed = wait_ai_status(ai, execution_id, {"COMPLETED", "FAILED", "BUSINESS_ERROR"}, timeout=90)
        print(json.dumps(completed, indent=2))
        return 0 if completed["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
