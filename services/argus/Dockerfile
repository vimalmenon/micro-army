FROM python:3.13-slim

WORKDIR /app
COPY services/argus/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/argus/src/ ./src/
COPY shared/ ./shared/
ENV PYTHONPATH=/app/src:/app/shared

# Headless Chromium for full-page screenshots (arm64 build + system deps).
RUN apt-get update && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
