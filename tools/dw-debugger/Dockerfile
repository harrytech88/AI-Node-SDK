# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY dw_debugger ./dw_debugger
RUN pip install --no-cache-dir .
RUN useradd --create-home --uid 10002 debugger
USER debugger
EXPOSE 8100
CMD ["uvicorn", "dw_debugger.app:app", "--host", "0.0.0.0", "--port", "8100"]
