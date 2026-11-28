FROM python:3.11-slim

# Prevent Python from writing .pyc files and enable unbuffered logging
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# curl for the container health check; Tesseract (Vietnamese + English) reads photos
# and scanned PDFs so their exercises can be quoted word for word (#226)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl tesseract-ocr tesseract-ocr-vie \
    && rm -rf /var/lib/apt/lists/*

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy Alembic migration config, source code and the data it reads at run time
# (source registry, domain policy, taxonomy, hand-listed sources, catalog sample)
COPY alembic.ini .
COPY alembic/ ./alembic/
COPY src/ ./src/
COPY data/ ./data/

# Security best practice: run container as non-root user
RUN useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Run migrations and start uvicorn server
CMD sh -c "alembic upgrade head && uvicorn assistant.backend.main:app --host 0.0.0.0 --port 8000"

