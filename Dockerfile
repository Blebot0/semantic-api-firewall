FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    HF_HOME=/app/.cache/huggingface

# SERVICE is the package under src/ (mock_apis, proxy, classifier, dashboard, agent)
ARG SERVICE=proxy
ENV SERVICE=${SERVICE}

COPY requirements.txt requirements-classifier.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$SERVICE" = "classifier" ]; then \
         pip install --no-cache-dir torch==2.4.1 \
           --index-url https://download.pytorch.org/whl/cpu \
         && pip install --no-cache-dir \
           "transformers>=4.44.0,<5.0" \
           "peft>=0.12.0,<1.0" \
           "accelerate>=1.3.0,<1.4" \
           "datasets>=2.21.0,<4.0" \
           "huggingface_hub>=0.24.0,<1.0"; \
       fi

COPY src/ ./src/

EXPOSE 8000

CMD ["sh", "-c", "uvicorn src.${SERVICE}.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
