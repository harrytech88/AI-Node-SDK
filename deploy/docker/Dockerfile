# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/app/.venv/bin:$PATH \
    DW_CONFIG_FILE=/app/example/dw.yaml

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY ai-node-sdk /app/ai-node-sdk
COPY example /app/example
COPY mockup-services /app/mockup-services
COPY tools/dw-debugger /app/tools/dw-debugger
COPY tools/create-dw /app/tools/create-dw

RUN pip install --no-cache-dir "uv==0.13.9" \
    && uv sync --frozen --no-dev --package ai-dw-sdk --package sample-dw \
    && rm -rf /app/tools/create-dw

RUN useradd --create-home --uid 10001 dw \
    && mkdir -p /app/example/artifacts \
    && chown -R dw:dw /app

USER dw

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"

CMD ["ai-node-service", "serve", "--config", "/app/example/dw.yaml", "--package", "sample_dw.main:create_package"]
