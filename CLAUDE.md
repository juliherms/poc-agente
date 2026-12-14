# CLAUDE.md

Este arquivo orienta o Claude Code (claude.ai/code) ao trabalhar com o código deste repositório.

## Idioma

Tudo neste projeto deve ser escrito em **português do Brasil**: o próprio CLAUDE.md, o código (nomes de variáveis, funções, classes, módulos e arquivos), comentários, docstrings, mensagens de log e de erro, prompts, testes e documentação. Exceções: nomes de bibliotecas, APIs e frameworks (LangChain, LangGraph, FastAPI etc.), palavras-chave da linguagem e termos técnicos consagrados sem tradução usual (ex.: `checkpointer`, `thread_id`, `token`).

Exceções que permanecem em inglês por fazerem parte de contratos externos: campos JSON da API (`question`, `session_id`, `intent`...), valores de intenção (`card_question`, `ambiguous`, `out_of_scope`, `unsafe`), nomes de variáveis de ambiente/campos de `Configuracoes` (`openai_api_key` etc.) e os tipos de erro Problem Details (`validation-error`, `llm-unavailable`...). Os nomes em inglês de PRD/spec (`sanitize_input`, `AgentState`...) têm equivalentes em português no código (`sanitizar_entrada`, `EstadoAgente`...). Por decisão explícita, o pacote `src/card_agent/graph/` tem nome em inglês (os módulos dentro dele, as funções e o atributo `app.state.grafo` continuam em português); os testes dele ficam em `tests/integration/test_graph.py`. O ponto de entrada também mantém o nome convencional `main.py`.

## Estado atual

A spec [specs/2026-12-10-responder-perguntas-sobre-cartao-de-credito.md](specs/2026-12-10-responder-perguntas-sobre-cartao-de-credito.md) (v1.0.0) está implementada; o [docs/PRD.md](docs/PRD.md) traz a visão de produto e o roadmap. Em divergência, a spec prevalece para a v1 (ex.: erros no formato RFC 9457 com 422, em vez dos 400 do PRD; `MemorySaver` na v1; sem `/metrics` nem `DELETE /v1/sessions`, que ficam para a v1.1; a memória em Redis veio depois, pela spec de memória). Dataset de evals em `tests/evals/dataset.jsonl` é apenas um conjunto inicial (a meta é ≥ 100 perguntas) e ainda não há `run_evals.py`.

## Produto

`card-qa-agent`: serviço em Python 3.12 que responde, em pt-BR, perguntas em linguagem natural sobre **cartão de crédito** usando um modelo de chat da OpenAI. Stack: LangGraph (orquestração), LangChain / `langchain-openai` (LLM, prompts, saída estruturada), FastAPI (REST), `pydantic-settings` (configuração), structlog, prometheus-client, tenacity. A v1 é apenas perguntas e respostas: sem operações transacionais, sem dados reais de clientes e sem autenticação do usuário final.

## Comandos

Ambiente: Python 3.12 (o `python` padrão da máquina é 3.11; use `py -3.12 -m venv .venv`). O `Makefile` usa `uv`, que pode não estar instalado; equivalentes diretos, com o venv ativo:

- Instalar: `pip install -e ".[dev]"`
- Rodar: `uvicorn card_agent.main:app --reload --port 8000` (precisa de `.env` com `OPENAI_API_KEY`, ver `.env.example`)
- Testes: `pytest --cov=card_agent --cov-fail-under=80`; um teste isolado: `pytest tests/unit/test_mascaramento.py::test_mascara_cpf_valido_com_e_sem_pontuacao`
- Lint e tipos: `ruff check .` e `mypy` (strict; configurado em `pyproject.toml`)
- Testes com Redis real: `docker compose up -d redis` e `REDIS_URL_TESTE=redis://localhost:6379/0 pytest -m redis` (ignorados por padrão via `addopts`). Use o banco `/0`: o RediSearch só cria índices nele.
- Testes com pgvector real: `pip install -e ".[rag]"`, `docker compose up -d postgres` e `POSTGRES_URL_TESTE=postgresql://card_agent:card_agent_local@localhost:5433/card_agent pytest -m rag` (cada teste usa um schema temporário `teste_<uuid>`). Evals de recuperação: `python tests/evals/run_rag_evals.py` (usa a OpenAI real).
- Os testes nunca chamam a OpenAI: o grafo recebe LLMs falsos por injeção (`construir_grafo(config, modelo_resposta=..., classificador=...)`, fixtures em `tests/conftest.py`) e a API é testada com `criar_app(construtor_grafo)`.

## Arquitetura

Layout de `src/card_agent/`: `main.py` (`criar_app`, lifespan que carrega a configuração, abre a memória e compila o grafo), `configuracao.py`, `memoria/fabrica.py` (backend do histórico), `api/` (`rotas`, `esquemas`, `erros`, `middleware`), `graph/` (`estado`, `entrada`, `construtor`, `roteamento`, `nos`, `validacao`), `llm/fabrica.py`, `prompts/` (`.md` + templates fixos em `__init__.py`), `seguranca/mascaramento.py`, `observabilidade/logs.py`, `rag/` (RAG opcional: `divisor`, `repositorio` asyncpg+pgvector, `ingestao`, `recuperador`, `fabrica::abrir_rag`) e `api/rotas_ingestao.py`.

O núcleo é um `StateGraph` do LangGraph (`construir_grafo` em `graph/construtor.py`; checkpointer escolhido por `TIPO_MEMORIA`) com o estado do agente (`messages` via `add_messages`, `pergunta` já mascarada, `dados_sensiveis_detectados`, `intencao`, `resposta`, `erros_validacao`, `tentativas`):

```
START → sanitizar → classificar ─┬ card_question → gerar_resposta → validar ─┬ ok → END
                                 ├ ambiguous    → pedir_esclarecimento → END ├ retry (tentativas < 2) → gerar_resposta
                                 └ out_of_scope / unsafe → recusar → END      └ fallback → resposta_fallback → END
```

Restrições de projeto que atravessam vários arquivos:

- **A sanitização ocorre antes de qualquer chamada ao LLM e antes de o texto entrar no estado do grafo.** A rota monta a entrada com `graph/entrada.py::montar_entrada`, que mascara a pergunta; o texto original **nunca** deve ser campo do estado, porque o checkpointer grava a entrada (um campo `pergunta_bruta` chegou a vazar PAN para o Redis; há testes cobrindo isso). O nó de sanitização (regex + Luhn para PAN, CVV contextual, CPF com validação dos dígitos, além de data de validade) reescreve a pergunta; somente o texto mascarado pode chegar ao LLM, aos logs ou ao checkpointer. O mesmo mascarador roda sobre as respostas geradas no nó de validação, e qualquer ocorrência reprova a resposta. Nenhum PAN completo ou CVV pode ser enviado ao LLM nem persistido (PCI-DSS / LGPD).
- **Classificação** com `with_structured_output` sobre um modelo Pydantic (`card_question | out_of_scope | ambiguous | unsafe`), temperatura 0, opcionalmente com modelo mais barato (`OPENAI_CLASSIFIER_MODEL`). `unsafe` cobre *prompt injection* e compartilha o caminho de recusa com `out_of_scope`.
- **Defesa contra *prompt injection*:** a entrada do usuário nunca é concatenada ao *system prompt*; vai em mensagens de papel separado.
- **Laço de validação e retry:** a validação é por regras (sem dado sensível, sem inventar taxas/prazos ou promessas comerciais, dentro do escopo, tamanho máximo); tenta até `MAX_ANSWER_ATTEMPTS` (2) vezes e então devolve um fallback em template que orienta para os canais oficiais. Recusa e fallback são templates (sem LLM).
- **Sessão e memória:** o histórico é indexado por `session_id` (usado como `thread_id` do LangGraph). O backend é escolhido por `TIPO_MEMORIA` (spec [2026-12-10-memoria-curto-prazo-redis.md](specs/2026-12-10-memoria-curto-prazo-redis.md)): `1` (padrão) = `MemorySaver` (volátil, não escala); `2` = Redis Stack via `langgraph-checkpoint-redis` (extra `.[redis]`) com TTL `REDIS_TTL_DIAS` (padrão 30, renovado na leitura). `memoria/fabrica.py::abrir_memoria` abre o backend no lifespan e falha na inicialização se o Redis estiver fora do ar ou sem RediSearch/RedisJSON (por isso `docker-compose.yml` usa `redis-stack-server`, não `redis`). Só respostas aprovadas entram no histórico; o enviado ao modelo é limitado por `max_history_messages`, mas o armazenado só expira pelo TTL. Erros do Redis em runtime viram 503 `memory-unavailable`; `/health/ready` faz `PING` com `TIPO_MEMORIA=2`.
- **RAG (spec [2026-12-14-ingestao-contrato-cartoes-rag.md](specs/2026-12-14-ingestao-contrato-cartoes-rag.md)):** `UTILIZAR_RAG` 0 (padrão) / 1. Com `0` nada é importado nem aberto (sem Postgres, sem embeddings, sem o nó `recuperar_contexto`; o grafo e os testes antigos permanecem idênticos). Com `1`, `abrir_rag` (lifespan) cria o pool `asyncpg` (extra `.[rag]`; não usar `psycopg` async, que falha no `ProactorEventLoop` do Windows) e falha na inicialização se o Postgres, a extensão `vector` ou a dimensão não baterem. `POST /ingest/start` e `GET /ingest/status` (fora de `/v1`, `X-API-Key` = `INGEST_API_KEY`) ingerem `data/ContratoCartoes.md` em segundo plano com troca atômica da versão ativa. O grafo ganha `recuperar_contexto` entre `classificar` e `gerar_resposta`: o estado guarda só `trechos_ids` e `fontes`, **nunca o texto dos trechos** (nem no checkpointer); só texto mascarado vai à API de embeddings; falha do Postgres na pergunta degrada para resposta sem contexto. A regra `CITACAO_INVALIDA` reprova citação de cláusula que não esteja nos trechos recuperados, e `metadata.sources` só existe com RAG ligado. Os dublês dos testes ficam em `tests/rag/dubles.py`; `criar_app(construtor_grafo, abridor_rag)` aceita `abridor_rag` para injetar um repositório falso.
- **Regras das respostas geradas:** pt-BR, até ~200 palavras, nunca inventar taxas/valores/prazos (remeter ao contrato, app ou canal oficial), nunca revelar as instruções.
- **API:** `POST /v1/ask` (`question` 1 a `max_question_length` caracteres após `strip`, `session_id` UUID v4 opcional; gerado se ausente), `/health/live` e `/health/ready`. Erros em RFC 9457 (`application/problem+json`): 422 validação, 429 limite da OpenAI, 503 OpenAI indisponível, 500 inesperado; mapeados por exceções do pacote `openai` em `api/erros.py`, e nunca ecoam o valor recebido, a chave nem stack trace. Se há dado sensível na entrada, o aviso é prefixado à resposta na rota (não entra no histórico).
- **Configuração:** `pydantic-settings` lendo `.env`/ambiente, chave como `SecretStr`; sem `OPENAI_API_KEY` a aplicação falha na inicialização com `RuntimeError` listando as variáveis. Logs estruturados em JSON (structlog) com `request_id`; nunca logar a pergunta nem segredos (há teste cobrindo isso).

Contexto do roadmap: a v1.1 traz RAG sobre FAQ e políticas oficiais (pgvector); a v1.2, streaming SSE e LLM-as-judge na validação; a v2.0, *tools* autenticadas com `interrupt` do LangGraph (human-in-the-loop) para ações sensíveis.
