FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

RUN useradd --create-home --uid 10001 mock
USER mock

EXPOSE 8001 8002
CMD ["uvicorn", "mock_llm.app:app", "--host", "0.0.0.0", "--port", "8001"]
