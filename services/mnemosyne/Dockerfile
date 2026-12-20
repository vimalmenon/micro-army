FROM python:3.13-slim

WORKDIR /app
COPY services/mnemosyne/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/mnemosyne/src/ ./src/
COPY services/mnemosyne/scripts/ ./scripts/
COPY shared/ ./shared/
ENV PYTHONPATH=/app/src:/app/shared

RUN mkdir -p /data

EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
