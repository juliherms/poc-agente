# card-qa-agent

Agente que responde perguntas sobre cartão de crédito via `POST /v1/ask` (FastAPI + LangGraph + OpenAI).
Especificação: [specs/2026-12-10-responder-perguntas-sobre-cartao-de-credito.md](specs/2026-12-10-responder-perguntas-sobre-cartao-de-credito.md).

## Execução local

```bash
cp .env.example .env          # preencher OPENAI_API_KEY
make install                  # ou: pip install -e ".[dev]"
make run                      # ou: uvicorn card_agent.main:app --port 8000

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

## RAG sobre o contrato dos cartões (opcional)

Com `UTILIZAR_RAG=1` o agente responde com base no `data/ContratoCartoes.md` (PostgreSQL + pgvector), citando a cláusula e devolvendo `metadata.sources`. Com `UTILIZAR_RAG=0` (padrão) nada muda: sem Postgres, sem embeddings. Detalhes na spec [specs/2026-12-14-ingestao-contrato-cartoes-rag.md](specs/2026-12-14-ingestao-contrato-cartoes-rag.md).

```bash
pip install -e ".[rag]"
docker compose up -d postgres   # PostgreSQL 17 + pgvector (porta 5433)
# no .env: UTILIZAR_RAG=1 e INGEST_API_KEY=<chave com 16+ caracteres>
uvicorn card_agent.main:app --port 8000

curl -X POST http://localhost:8000/ingest/start  -H "X-API-Key: <chave>"   # 202; ?force=true reingere
curl         http://localhost:8000/ingest/status -H "X-API-Key: <chave>"
```

A ingestão usa a OpenAI (`text-embedding-3-small`) e troca a versão ativa de forma atômica: reingerir não tira a base do ar. Avaliar a recuperação (usa a OpenAI real): `python tests/evals/run_rag_evals.py`.

## Testes e qualidade

```bash
make test    # pytest com cobertura mínima de 80%; não chama a OpenAI real
make lint    # ruff + mypy --strict

# Com serviços reais (ignorados por padrão)
REDIS_URL_TESTE=redis://localhost:6379/0 pytest -m redis
POSTGRES_URL_TESTE=postgresql://card_agent:card_agent_local@localhost:5433/card_agent pytest -m rag
```

## Docker

```bash
docker build -t card-qa-agent .
docker run --env-file .env -p 8000:8000 card-qa-agent
```
