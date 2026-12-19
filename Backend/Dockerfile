# FastAPI backend. Used by the root docker-compose.yml; Render builds from render.yaml instead.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/app/.models \
    SOURCE_DIR=/data/source

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Download the embedding and reranker models into the image (~200 MB), so the first question
# doesn't wait for them and the container works offline apart from the Groq API.
COPY embeddings.py config.py warm_models.py ./
RUN python warm_models.py

COPY . .
RUN chmod +x docker-entrypoint.sh && mkdir -p /data/source

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=180s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
