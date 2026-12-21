FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app

COPY services/capture/requirements.txt ./requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt && playwright install --with-deps chromium

COPY services/capture/src/ ./src/
COPY services/capture/tests/ ./tests/
COPY services/capture/pytest.ini ./pytest.ini

# Kubernetes passes the capture flags as args, replacing the image CMD.
ENTRYPOINT ["python", "-m", "capture"]
