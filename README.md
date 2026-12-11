# card-qa-agent

Agente que responde perguntas sobre cartão de crédito via `POST /v1/ask` (FastAPI + LangGraph + OpenAI).
Especificação: [specs/2026-12-10-responder-perguntas-sobre-cartao-de-credito.md](specs/2026-12-10-responder-perguntas-sobre-cartao-de-credito.md).

## Execução local

```bash
cp .env.example .env          # preencher OPENAI_API_KEY
make install                  # ou: pip install -e ".[dev]"
make run                      # ou: uvicorn card_agent.principal:app --port 8000

curl -X POST http://localhost:8000/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "O que é o crédito rotativo?"}'
```

A documentação OpenAPI fica em `http://localhost:8000/docs`.

## Memória da conversa (Redis opcional)

Por padrão (`TIPO_MEMORIA=1`) o histórico fica na memória do processo e some ao reiniciar. Para persistir com TTL de 30 dias:

```bash
pip install -e ".[redis]"
docker compose up -d redis      # Redis Stack (RediSearch + RedisJSON)
# no .env: TIPO_MEMORIA=2  (REDIS_URL, REDIS_TTL_DIAS e REDIS_TTL_RENOVAR_NA_LEITURA são opcionais)
```

## Testes e qualidade

```bash
make test    # pytest com cobertura mínima de 80%; não chama a OpenAI real
make lint    # ruff + mypy --strict
```

## Docker

```bash
docker build -t card-qa-agent .
docker run --env-file .env -p 8000:8000 card-qa-agent
```
