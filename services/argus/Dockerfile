FROM mcr.microsoft.com/playwright/python:v1.64.1-noble

WORKDIR /app
COPY services/argus/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/argus/src/ ./src/
COPY shared/ ./shared/
ENV PYTHONPATH=/app/src:/app/shared

EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
