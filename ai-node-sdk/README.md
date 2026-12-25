# ai-dw-sdk

Python Digital Worker AI Node SDK (`dw_sdk`) and the reference **AI Node Service** runtime.

PyPI distribution: `ai-dw-sdk`.

See the repository root `README.md` and `docs/` for the design baseline.

Quick start from the repository root:

```bash
uv sync --all-packages
uv run pytest
uv run ai-node-service serve --package sample_dw.main:create_package
```

The SDK is async-first and intentionally small. It does not implement a workflow
engine, Graph registry, component registry, checkpoint engine, or scheduler.
Flowable owns business orchestration; LangGraph owns Graph state/checkpoints.
