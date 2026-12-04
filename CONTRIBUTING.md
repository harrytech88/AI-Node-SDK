# Contributing

## Development setup

```bash
uv sync --all-packages
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests
```

Postgres-backed conformance tests:

```bash
POSTGRES_PORT=55432 docker compose -f docker-compose.all.yml up -d postgres
export DW_TEST_POSTGRES_DSN=postgresql://dw:dw@127.0.0.1:55432/dw
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests
```

## Before opening a pull request

```bash
uv run ruff check ai-node-sdk example mockup-services scripts tools
uv run mypy ai-node-sdk/src --ignore-missing-imports
uv run pytest ai-node-sdk/tests example/tests mockup-services/tests tools/dw-debugger/tests
```

Regenerate API artifacts when routes/contracts change:

```bash
uv run python scripts/generate_api_reference.py
uv run python scripts/export_openapi.py
```

## Engineering rules

- New source files must start with the project copyright/SPDX header.
- Keep Flowable as the BPMN owner and LangGraph as the Graph/checkpoint owner.
- Do not add a custom Graph/Component/Tool registry or workflow/checkpoint engine.
- Preserve at-least-once semantics: document duplicate/replay behavior for every
  event, resume and side-effect change.
- Never put secrets or raw business payloads in logs, metrics or public errors.
- Add a regression test for every bug fix and a migration for every schema change.
- Reuse `NodeContext.call_tool()` for outbound side effects so idempotency keys
  and cancellation fencing stay consistent.
- Resource manifests must include an immutable `sha256`; changing content
  requires a new resource version and hash.

## License

By contributing to this repository, you agree that your contributions are
licensed under the [MIT License](LICENSE).

## Commit and release

- Prefer small, focused commits with a clear scope (`feat:`, `fix:`, `docs:`,
  `build:`, `ci:`).
- CI must be green before merge.
- Release images are built from the frozen `uv.lock` and digest-pinned base images.
- Update `docs/TECH_DEBT.md` when closing a tracked item.
