# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Export or verify the FastAPI OpenAPI snapshot."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ai_node_service.app import create_app
from ai_node_service.settings import AppSettings

TARGET = Path(__file__).parents[1] / "docs" / "api" / "openapi.json"


def render() -> str:
    app = create_app(
        settings=AppSettings(),
        package_target="sample_dw.main:create_package",
        start_workers=False,
    )
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generated = render()
    if args.check:
        if not TARGET.is_file() or TARGET.read_text(encoding="utf-8") != generated:
            print(f"OpenAPI snapshot is out of date: {TARGET}", file=sys.stderr)
            return 1
        print(f"OpenAPI snapshot is up to date: {TARGET}")
        return 0
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(generated, encoding="utf-8")
    print(f"Wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
