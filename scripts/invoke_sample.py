# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Invoke the sample document-review Graph through the HTTP service."""

from __future__ import annotations

import argparse
import json
import uuid

import httpx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--document-id", default="doc-1")
    parser.add_argument("--mode", choices=["strict", "standard"], default="standard")
    parser.add_argument("--requires-human", action="store_true")
    parser.add_argument("--artifact", default="file://inputs/contract.txt")
    parser.add_argument("--execution-id", default=f"exec-{uuid.uuid4()}")
    args = parser.parse_args()

    response = httpx.post(
        f"{args.url}/v1/invocations",
        json={
            "graph_id": "document-review",
            "execution_id": args.execution_id,
            "input": {
                "document_id": args.document_id,
                "review_mode": args.mode,
                "requires_human": args.requires_human,
            },
            "artifacts": [{"uri": args.artifact, "content_type": "text/plain"}],
        },
        timeout=120,
    )
    print(response.status_code, json.dumps(response.json(), indent=2))
    return 0 if response.status_code == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
