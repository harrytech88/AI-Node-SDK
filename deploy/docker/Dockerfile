FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DW_CONFIG_FILE=/app/example/dw.yaml

WORKDIR /app

COPY ai-node-sdk /app/ai-node-sdk
COPY example /app/example

RUN pip install --no-cache-dir /app/ai-node-sdk \
    && pip install --no-cache-dir /app/example

RUN useradd --create-home --uid 10001 dw \
    && mkdir -p /app/example/artifacts \
    && chown -R dw:dw /app

USER dw

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"

CMD ["ai-node-service", "serve", "--config", "/app/example/dw.yaml", "--package", "sample_dw.main:create_package"]
