FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY dw_debugger ./dw_debugger
RUN pip install --no-cache-dir .
RUN useradd --create-home --uid 10002 debugger
USER debugger
EXPOSE 8100
CMD ["uvicorn", "dw_debugger.app:app", "--host", "0.0.0.0", "--port", "8100"]
