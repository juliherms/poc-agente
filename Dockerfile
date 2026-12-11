FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# Executa como usuário não root
RUN useradd --create-home --uid 10001 agente
USER agente

EXPOSE 8000
CMD ["uvicorn", "card_agent.principal:app", "--host", "0.0.0.0", "--port", "8000"]
