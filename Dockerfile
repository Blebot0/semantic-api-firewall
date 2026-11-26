FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

# SERVICE is the package under src/ (mock_apis, proxy, classifier, dashboard, agent)
ARG SERVICE=proxy
ENV SERVICE=${SERVICE}

EXPOSE 8000

CMD ["sh", "-c", "uvicorn src.${SERVICE}.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
