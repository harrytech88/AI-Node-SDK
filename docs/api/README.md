# API documentation

Generated artifacts:

- `reference.md` — public Python API reference generated from module/class/function docstrings.
- `openapi.json` — deterministic FastAPI OpenAPI snapshot.

Regenerate after changing public contracts/routes:

```bash
uv run python scripts/generate_api_reference.py
uv run python scripts/export_openapi.py
```

CI verifies both files with `--check`; a stale snapshot fails the build.
