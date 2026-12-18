FROM --platform=linux/arm64 python:3.13.1-slim AS builder

WORKDIR /app
COPY services/agora/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM --platform=linux/arm64 python:3.13.1-slim
WORKDIR /app
COPY --from=builder /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY services/agora/src/ ./src/
COPY shared/ ./shared/
ENV PYTHONPATH=/app/src:/app/shared
ENV SERVICE_PORT=8000

EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port \"$SERVICE_PORT\""]
