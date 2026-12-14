FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
# Documento do RAG (lido por POST /ingest/start quando UTILIZAR_RAG=1)
COPY data ./data
RUN pip install --no-cache-dir ".[redis,rag]"

# Executa como usuário não root
RUN useradd --create-home --uid 10001 agente
USER agente

EXPOSE 8000
CMD ["uvicorn", "card_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
