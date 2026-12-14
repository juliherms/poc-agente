# SPEC — Memória de curto prazo configurável (em processo ou Redis)

> Especificação técnica para tornar configurável o armazenamento do histórico de conversa do `card-qa-agent`: memória em processo (`MemorySaver`) ou Redis, escolhida por variável de ambiente.

| Campo | Valor |
|---|---|
| **Componente** | `card-qa-agent` |
| **Versão da spec** | 1.0.0 |
| **Data** | 10/12/2026 |
| **Status** | Pronta para implementação |
| **Documentos relacionados** | `2026-12-10-responder-perguntas-sobre-cartao-de-credito.md` (spec base), `docs/analise-memoria-conversa.md` (análise do estado atual) |

**Convenções:** as palavras **DEVE**, **NÃO DEVE**, **DEVERIA** e **PODE** seguem a RFC 2119. Os requisitos usam a notação EARS (*Easy Approach to Requirements Syntax*), e os critérios de aceite usam Gherkin (Dado / Quando / Então).

---

## 1. Resumo

Hoje o histórico de conversa fica no `MemorySaver` do LangGraph, dentro do processo: some ao reiniciar, não é compartilhado entre réplicas e cresce sem expiração (ver `docs/analise-memoria-conversa.md`). Esta spec adiciona um segundo backend, **Redis**, e uma variável `TIPO_MEMORIA` no `.env` que escolhe qual usar:

| `TIPO_MEMORIA` | Backend | Persistência | Escala horizontal | TTL |
|---|---|---|---|---|
| `1` (padrão) | `MemorySaver` (memória do processo) | Não | Não | Não |
| `2` | Redis (via `langgraph-checkpoint-redis`) | Sim | Sim | Sim, padrão de 30 dias |

O Redis sobe localmente por `docker-compose`. O fluxo do grafo, a API e o limite de mensagens enviadas ao LLM (`MAX_HISTORY_MESSAGES`) **não mudam**: só muda onde o checkpointer guarda o estado.

```
                         TIPO_MEMORIA=1 ──▶ MemorySaver (processo)
FastAPI ─▶ grafo ─▶ checkpointer
                         TIPO_MEMORIA=2 ──▶ AsyncRedisSaver ──▶ Redis Stack (TTL 30 dias)
```

---

## 2. Escopo

**Dentro do escopo**
- Variável `TIPO_MEMORIA` (`1` ou `2`) no `.env`, validada na inicialização.
- Backend Redis para o checkpointer do grafo, com TTL configurável (padrão de 30 dias).
- `docker-compose.yml` com Redis para uso local e em homologação.
- Readiness que reflete a saúde do Redis quando `TIPO_MEMORIA=2`.
- Testes dos dois backends.

**Fora do escopo**
- Memória de longo prazo, RAG ou busca semântica no histórico.
- Redis em cluster ou Sentinel (a biblioteca suporta; fica para quando houver necessidade).
- Endpoint `DELETE /v1/sessions/{id}` (previsto na v1.1 da spec base; recomendado aqui, ver §8.3).
- Migração de conversas já existentes na memória do processo (não há o que migrar: ela é volátil).

---

## 3. Requisitos funcionais

| ID | Requisito (EARS) |
|---|---|
| **RF-01** | O sistema **DEVE** ler a variável `TIPO_MEMORIA` do `.env` ou do ambiente. |
| **RF-02** | **QUANDO** `TIPO_MEMORIA` não for informada, o sistema **DEVE** assumir `1` (memória em processo), preservando o comportamento atual. |
| **RF-03** | **QUANDO** `TIPO_MEMORIA` for `1`, o sistema **DEVE** usar o `MemorySaver` e **NÃO DEVE** abrir conexão com o Redis, mesmo que `REDIS_URL` esteja definida. |
| **RF-04** | **QUANDO** `TIPO_MEMORIA` for `2`, o sistema **DEVE** guardar o histórico no Redis usando o `AsyncRedisSaver` do `langgraph-checkpoint-redis`. |
| **RF-05** | **SE** `TIPO_MEMORIA` tiver qualquer valor diferente de `1` ou `2`, a aplicação **DEVE** falhar na inicialização com mensagem que cite a variável e os valores aceitos. |
| **RF-06** | **QUANDO** `TIPO_MEMORIA` for `2`, o sistema **DEVE** aplicar aos dados da conversa um TTL de `REDIS_TTL_DIAS` dias (padrão `30`). |
| **RF-07** | **QUANDO** `TIPO_MEMORIA` for `2` e `REDIS_TTL_RENOVAR_NA_LEITURA` for `true`, o sistema **DEVE** renovar o TTL a cada leitura da sessão (expiração deslizante), de modo que a sessão só expire após `REDIS_TTL_DIAS` dias **sem uso**. |
| **RF-08** | **QUANDO** `TIPO_MEMORIA` for `2`, o sistema **DEVE** criar os índices do checkpointer no Redis na inicialização, de forma idempotente (sem apagar dados já existentes). |
| **RF-09** | **QUANDO** `TIPO_MEMORIA` for `2`, o histórico de uma sessão **DEVE** sobreviver à reinicialização da aplicação e ser visível por qualquer instância que aponte para o mesmo Redis. |
| **RF-10** | O limite `MAX_HISTORY_MESSAGES` **DEVE** continuar aplicado às mensagens enviadas ao LLM, independentemente do backend. |
| **RF-11** | O repositório **DEVE** conter um `docker-compose.yml` que suba um Redis com os módulos exigidos pelo checkpointer, com persistência em volume. |
| **RF-12** | `GET /health/ready` **DEVE** responder `503` quando `TIPO_MEMORIA=2` e o Redis não responder ao `PING`. Com `TIPO_MEMORIA=1`, o comportamento atual se mantém. |

---

## 4. Requisitos não funcionais

| ID | Categoria | Requisito |
|---|---|---|
| **RNF-01** | Inicialização | **SE** `TIPO_MEMORIA=2` e o Redis estiver inacessível ou sem os módulos necessários, a aplicação **DEVE** falhar na inicialização (*fail fast*) com mensagem clara. |
| **RNF-02** | Segurança | A `REDIS_URL` pode conter senha. Ela **NÃO DEVE** aparecer em logs, respostas de erro ou `repr` da configuração (usar `SecretStr`). |
| **RNF-03** | Privacidade | O Redis guarda apenas texto **já mascarado** (o mascaramento acontece antes do checkpointer, na spec base). **NÃO DEVE** ser armazenado PAN, CVV ou CPF completos. |
| **RNF-04** | Resiliência | **SE** o Redis ficar indisponível durante uma requisição, a API **DEVE** responder `503` no formato Problem Details, sem *stack trace* e sem a URL de conexão. |
| **RNF-05** | Operação | O Redis **DEVE** ter persistência habilitada (AOF) para que o histórico sobreviva à reinicialização do contêiner. |
| **RNF-06** | Operação | A porta do Redis no `docker-compose` **DEVE** ser publicada apenas em `127.0.0.1`. |
| **RNF-07** | Compatibilidade | Os testes que **não** exigem Redis **DEVEM** continuar rodando sem Redis e sem rede. Testes que exigem Redis **DEVEM** ser marcados e ignorados por padrão. |
| **RNF-08** | Qualidade | Código tipado (`mypy --strict`), lint com `ruff` e cobertura ≥ 80%, mantendo as metas da spec base. |
| **RNF-09** | Dependências | A dependência do Redis **DEVE** ser um *extra* opcional (`pip install -e ".[redis]"`); quem usa só `TIPO_MEMORIA=1` não precisa instalá-la. |

---

## 5. Configuração (`.env`)

### 5.1 Novas variáveis em `.env.example`

```dotenv
# ── Memória de curto prazo (histórico de conversa) ─
# 1 = memória do processo (volátil, padrão)
# 2 = Redis (persistente, compartilhado entre instâncias, com TTL)
TIPO_MEMORIA=1

# Usadas somente quando TIPO_MEMORIA=2
REDIS_URL=redis://localhost:6379/0
REDIS_TTL_DIAS=30
REDIS_TTL_RENOVAR_NA_LEITURA=true
```

| Variável | Tipo | Padrão | Regras |
|---|---|---|---|
| `TIPO_MEMORIA` | inteiro | `1` | Somente `1` ou `2` |
| `REDIS_URL` | `SecretStr` | `redis://localhost:6379/0` | Obrigatória quando `TIPO_MEMORIA=2`. Aceita `redis://` e `rediss://` (TLS) |
| `REDIS_TTL_DIAS` | inteiro | `30` | ≥ 1. A biblioteca trabalha em minutos: `dias × 24 × 60` (30 dias = 43.200 min) |
| `REDIS_TTL_RENOVAR_NA_LEITURA` | booleano | `true` | `true`: expiração deslizante. `false`: expira `REDIS_TTL_DIAS` dias após a **última escrita** |

### 5.2 Alterações em `Configuracoes`

```python
# src/card_agent/configuracao.py (trecho acrescentado)
from typing import Literal

class Configuracoes(BaseSettings):
    ...
    tipo_memoria: Literal[1, 2] = 1
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    redis_ttl_dias: int = Field(30, ge=1)
    redis_ttl_renovar_na_leitura: bool = True
```

A mensagem de falha do RF-05 vem do mesmo tratamento de `ValidationError` já existente em `obter_configuracoes()` (lista os nomes das variáveis, nunca os valores).

---

## 6. Docker Compose do Redis

### 6.1 Por que Redis Stack e não o Redis "comum"

O `AsyncRedisSaver` guarda checkpoints como documentos JSON e os consulta por índices de busca. Isso exige os módulos **RedisJSON** e **RediSearch**, que **não** vêm no `redis:7` oficial. A imagem `redis/redis-stack-server` já os inclui. Usar o Redis comum faz a inicialização falhar ao criar os índices (RNF-01).

### 6.2 `docker-compose.yml`

```yaml
services:
  redis:
    image: redis/redis-stack-server:7.4.0-v3   # fixar a tag; confirmar a mais recente no Docker Hub
    container_name: card-agent-redis
    restart: unless-stopped
    ports:
      - "127.0.0.1:6379:6379"                  # somente localhost (RNF-06)
    environment:
      REDIS_ARGS: "--appendonly yes --appendfsync everysec --maxmemory 512mb --maxmemory-policy noeviction"
    volumes:
      - redis-dados:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 3s
      retries: 5

volumes:
  redis-dados:
```

| Opção | Motivo |
|---|---|
| `--appendonly yes` | Persistência (AOF): o histórico sobrevive a reinicializações (RNF-05) |
| `--maxmemory 512mb` + `noeviction` | Limita o consumo. Com `noeviction`, ao encher o Redis **recusa novas escritas** em vez de apagar conversas em silêncio; a API responde 503 (RNF-04). Isso torna o problema visível. Ajustar o limite após medir o volume (§8.2) |
| `127.0.0.1:6379` | Evita expor o Redis na rede |
| `volumes` | Dados em volume nomeado, não no contêiner |

> **Produção:** exige autenticação (`--requirepass` ou ACL), TLS (`rediss://`) e rede privada. Nada disso está no compose local e deve ser tratado pelo time de infraestrutura.

> **Banco 0 obrigatório:** o RediSearch só cria índices no banco `0`. Com `redis://.../15` a inicialização falha com `Cannot create index on db != 0`. Use sempre `/0` em `REDIS_URL` (e em `REDIS_URL_TESTE`).

### 6.3 Uso

```bash
docker compose up -d redis          # sobe e aguarda o healthcheck
# no .env: TIPO_MEMORIA=2
uvicorn card_agent.principal:app --port 8000
docker compose down                 # mantém o volume; use `down -v` para apagar os dados
```

---

## 7. Design

### 7.1 Fábrica do checkpointer

Um módulo novo escolhe o backend. O construtor do grafo já aceita `checkpointer` como parâmetro; falta apenas criá-lo no *lifespan*, porque o `AsyncRedisSaver` precisa de `await` (`asetup`) e de fechamento ordenado.

```python
# src/card_agent/memoria/fabrica.py
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from card_agent.configuracao import Configuracoes


@asynccontextmanager
async def abrir_checkpointer(config: Configuracoes) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """Entrega o checkpointer conforme TIPO_MEMORIA e o fecha ao encerrar a aplicação."""
    if config.tipo_memoria == 1:
        yield MemorySaver()
        return

    # Importação tardia: o extra `redis` só é exigido quando TIPO_MEMORIA=2.
    from langgraph.checkpoint.redis.aio import AsyncRedisSaver

    ttl = {
        "default_ttl": config.redis_ttl_dias * 24 * 60,          # minutos
        "refresh_on_read": config.redis_ttl_renovar_na_leitura,
    }
    async with AsyncRedisSaver.from_conn_string(
        config.redis_url.get_secret_value(), ttl=ttl
    ) as saver:
        await saver.asetup()   # cria índices (idempotente); falha se faltarem módulos ou conexão
        yield saver
```

### 7.2 Integração no *lifespan*

```python
# src/card_agent/principal.py (trecho)
@asynccontextmanager
async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
    config = obter_configuracoes()
    configurar_logs(config.log_level)
    app.state.configuracoes = config
    async with abrir_checkpointer(config) as checkpointer:
        app.state.checkpointer = checkpointer
        app.state.grafo = construtor_grafo(config, checkpointer)
        yield
```

`criar_app(construtor_grafo)` passa a receber `(config, checkpointer)`. Os testes existentes continuam injetando LLMs falsos e usam `TIPO_MEMORIA=1` por padrão.

### 7.3 Readiness

```python
# src/card_agent/api/rotas.py (trecho)
if config.tipo_memoria == 2:
    try:
        await app.state.checkpointer._redis.ping()   # ver nota abaixo
    except Exception:
        return 503
```

> **Nota:** `_redis` é atributo interno da biblioteca. Preferir criar o cliente `redis.asyncio.Redis` na própria aplicação e passá-lo ao saver (`redis_client=...`), assim o `ping()` usa uma API pública e o ciclo de vida da conexão fica sob controle da aplicação.

### 7.4 Chave da sessão e dados guardados

- O `thread_id` continua sendo o `session_id`.
- A biblioteca grava no Redis os checkpoints do grafo, as escritas pendentes e um índice por `thread_id`, com o prefixo padrão da biblioteca. Cada passo do grafo gera um checkpoint, então uma pergunta produz vários registros.
- O conteúdo é o estado do grafo: mensagens **mascaradas**, intenção, resposta e contadores de tokens.

### 7.4.1 Entrada do grafo sem texto original

O checkpointer grava a **entrada** do grafo. Por isso a rota mascara a pergunta **antes** de invocá-lo (`graph/entrada.py::montar_entrada`) e o estado não tem campo para o texto original. Sem isso, o PAN completo era gravado no checkpoint (descoberto pelo teste `test_dado_sensivel_nao_chega_ao_redis`).

### 7.4.2 Alcance da renovação do TTL

`refresh_on_read` renova as chaves do checkpoint mais recente da sessão; checkpoints antigos mantêm o TTL original e expiram antes. Como o estado mais recente contém a conversa inteira, a sessão continua íntegra.

### 7.5 Interação com `MAX_HISTORY_MESSAGES`

O limite continua cortando só o que vai ao LLM. O Redis guarda a conversa inteira até o TTL vencer (mesmo comportamento da memória em processo, agora com expiração).

---

## 8. Viabilidade e recomendação sobre o TTL de 30 dias

### 8.1 É possível?

**Sim.** O `AsyncRedisSaver` tem suporte nativo a TTL: o parâmetro `ttl={"default_ttl": <minutos>, "refresh_on_read": <bool>}` aplica `EXPIRE` às chaves da conversa a cada escrita. 30 dias = 43.200 minutos. Verifiquei o código da versão 0.6.0, que resolve sem conflito com `langgraph` 1.3.x e `redis-py` 8.x no ambiente do projeto.

### 8.2 É recomendável?

**Tecnicamente sim, com ressalvas.**

| Ponto | Avaliação |
|---|---|
| **Expiração deslizante (`refresh_on_read=true`)** | Recomendada. Uma sessão ativa nunca expira no meio de uma conversa; só a inativa por 30 dias some. Com `false`, uma conversa longa e contínua perderia o contexto 30 dias após a última escrita, o que raramente é desejado. |
| **Privacidade / LGPD** | **Ponto de atenção.** Mesmo mascarado, o texto livre do usuário pode conter nome, endereço, telefone ou e-mail, que o mascarador não cobre. Guardar 30 dias amplia o risco e o escopo da LGPD (minimização e finalidade). Para um chat de dúvidas, a memória de curto prazo normalmente se justifica por horas ou poucos dias. A spec base e o PRD citavam **24 h** como exemplo. |
| **Consumo de memória** | O volume cresce com sessões × mensagens, e cada passo do grafo grava um checkpoint. Com `noeviction` e `maxmemory`, o Redis recusa escritas ao encher. **Medir** em teste de carga antes de fixar o limite; não há estimativa confiável sem isso. |
| **Valor para o produto** | 30 dias só faz sentido se o cliente retoma a mesma conversa (mesmo `session_id`) semanas depois. Se o front não guarda o `session_id`, o TTL longo apenas retém dados que ninguém reutiliza. |

**Recomendação:** manter `REDIS_TTL_DIAS` configurável com **padrão de 30**, como pedido, mas:
1. validar com Jurídico/DPO o prazo antes de produção;
2. implementar `DELETE /v1/sessions/{id}` junto (previsto na spec base v1.1) para atender pedidos de exclusão;
3. começar com um prazo menor em homologação (ex.: 1 a 7 dias) e aumentar só se houver necessidade real de retomada.

### 8.3 Riscos e mitigações

| Risco | Impacto | Mitigação |
|---|---|---|
| Redis sem os módulos Stack | Aplicação não inicia | Compose usa `redis-stack-server`; falha clara na inicialização (RNF-01) |
| Redis indisponível em runtime | 503 nas perguntas | Retorno Problem Details (RNF-04), readiness reflete o estado, alerta de infraestrutura |
| Memória do Redis esgotada | Novas escritas recusadas | `maxmemory` + `noeviction` tornam o problema explícito; monitorar uso |
| Retenção de dados pessoais por 30 dias | Exposição LGPD | Revisão jurídica, DELETE por sessão, prazo configurável |
| Mudança de API da biblioteca (0.x) | Quebra em atualização | Fixar versão no lockfile; teste de integração com Redis real |

---

## 9. Estrutura do projeto (alterações)

```
.
├── docker-compose.yml                  # novo
├── .env.example                        # + variáveis de §5.1
├── pyproject.toml                      # + extra `redis`; marcador de teste `redis`
├── src/card_agent/
│   ├── configuracao.py                 # + tipo_memoria, redis_*
│   ├── principal.py                    # lifespan usa abrir_checkpointer
│   ├── api/rotas.py                    # readiness considera o Redis
│   ├── graph/construtor.py             # sem mudanças (já aceita `checkpointer`)
│   └── memoria/
│       ├── __init__.py
│       └── fabrica.py                  # abrir_checkpointer(config)
└── tests/
    ├── unit/test_memoria_fabrica.py    # novo
    └── integration/test_memoria_redis.py   # novo (exige Redis)
```

### 9.1 Dependências

```toml
[project.optional-dependencies]
redis = ["langgraph-checkpoint-redis>=0.6,<0.7"]
dev = ["pytest", "pytest-asyncio", "pytest-cov", "httpx", "ruff", "mypy"]

[tool.pytest.ini_options]
markers = ["redis: exige um Redis Stack em execução (REDIS_URL_TESTE)"]
addopts = "-m 'not redis'"
```

A instalação traz também `redis`, `redisvl`, `numpy` e `orjson`. Fixar tudo no lockfile antes do deploy.

---

## 10. Estratégia de testes

| Nível | O que cobre | Como |
|---|---|---|
| Unitário | `TIPO_MEMORIA` ausente → `1`; valor `3` ou `abc` → falha clara; `TIPO_MEMORIA=1` não importa nem conecta ao Redis; conversão de dias para minutos (30 → 43.200); `REDIS_URL` não aparece em `repr` | `pytest`, sem rede |
| Unitário | `abrir_checkpointer` devolve `MemorySaver` com `1` e `AsyncRedisSaver` com `2` (com o saver substituído por dublê) | `pytest` + `monkeypatch` |
| Integração (Redis real) | Histórico sobrevive à recriação do grafo com o mesmo `thread_id`; sessões isoladas; TTL aplicado (> 0 e ≤ 30 dias) em chaves da sessão; renovação na leitura | `pytest -m redis`, Redis do `docker compose`, URL em `REDIS_URL_TESTE` |
| Integração | Falha de inicialização com Redis fora do ar e `TIPO_MEMORIA=2` | `pytest -m redis` (aponta para porta fechada) |
| API | `/health/ready` retorna 503 com Redis indisponível | `TestClient` |

> Os testes automáticos do CI **NÃO DEVEM** exigir Redis nem chamar a OpenAI real. Os testes `-m redis` rodam sob demanda ou em *job* com serviço Redis.

---

## 11. Critérios de aceite

```gherkin
Funcionalidade: Memória de curto prazo configurável

  Cenário: Padrão preserva o comportamento atual
    Dado que TIPO_MEMORIA não está definida
    Quando a aplicação inicia
    Então o histórico é guardado em memória do processo
    E nenhuma conexão com o Redis é aberta

  Cenário: Memória em processo explícita
    Dado que TIPO_MEMORIA=1 e o Redis está desligado
    Quando a aplicação inicia e recebo perguntas com o mesmo session_id
    Então a aplicação funciona e a segunda pergunta usa o contexto da primeira

  Cenário: Histórico no Redis
    Dado que TIPO_MEMORIA=2 e o Redis do docker compose está saudável
    Quando envio "O que é o crédito rotativo?" com session_id "S1"
    E envio "E se eu pagar só o mínimo?" com session_id "S1"
    Então a segunda resposta considera o contexto da primeira

  Cenário: Histórico sobrevive à reinicialização
    Dado que TIPO_MEMORIA=2 e enviei uma pergunta com session_id "S1"
    Quando reinicio a aplicação
    E envio uma pergunta de acompanhamento com session_id "S1"
    Então o contexto da pergunta anterior é considerado

  Cenário: Histórico compartilhado entre instâncias
    Dado duas instâncias da aplicação com TIPO_MEMORIA=2 e o mesmo REDIS_URL
    Quando envio a primeira pergunta à instância A e a seguinte, com o mesmo session_id, à instância B
    Então a instância B considera o contexto da primeira pergunta

  Cenário: TTL de 30 dias
    Dado que TIPO_MEMORIA=2 e REDIS_TTL_DIAS=30
    Quando envio uma pergunta com session_id "S1"
    Então as chaves da sessão no Redis têm TTL maior que 0 e no máximo 2.592.000 segundos

  Cenário: TTL renovado na leitura
    Dado que REDIS_TTL_RENOVAR_NA_LEITURA=true e o TTL da sessão foi reduzido manualmente
    Quando envio uma nova pergunta com o mesmo session_id
    Então o TTL da sessão volta a ficar próximo de 30 dias

  Cenário: TTL configurável
    Dado que REDIS_TTL_DIAS=7
    Quando envio uma pergunta
    Então o TTL das chaves da sessão é no máximo 604.800 segundos

  Cenário: Valor inválido de TIPO_MEMORIA
    Dado que TIPO_MEMORIA=3
    Quando inicio a aplicação
    Então a inicialização falha com mensagem citando TIPO_MEMORIA

  Cenário: Redis fora do ar na inicialização
    Dado que TIPO_MEMORIA=2 e o Redis está desligado
    Quando inicio a aplicação
    Então a inicialização falha com mensagem clara, sem exibir a REDIS_URL

  Cenário: Redis cai durante a operação
    Dado que a aplicação está no ar com TIPO_MEMORIA=2
    Quando o Redis fica indisponível e envio uma pergunta
    Então recebo status 503 no formato Problem Details
    E /health/ready responde 503

  Cenário: Dados sensíveis não chegam ao Redis
    Dado que TIPO_MEMORIA=2
    Quando envio "Meu cartão 4111 1111 1111 1111 foi recusado"
    Então nenhuma chave do Redis contém "4111 1111 1111 1111"
```

### Definição de pronto (DoD)

- [ ] Todos os cenários acima passam (os de Redis, com `pytest -m redis`).
- [ ] `docker compose up -d redis` sobe e fica `healthy`.
- [ ] `.env.example` documenta as quatro novas variáveis; `.env` continua fora do versionamento.
- [ ] Nenhum segredo (`REDIS_URL` com senha) em logs, verificado por teste.
- [ ] Testes sem Redis continuam passando sem Redis; `ruff` e `mypy` sem erros; cobertura ≥ 80%.
- [ ] `docs/analise-memoria-conversa.md` e o `CLAUDE.md` atualizados com o novo backend.
- [ ] Prazo de retenção validado com Jurídico/DPO antes de produção.

---

## 12. Decisões de arquitetura (ADR resumido)

| # | Decisão | Motivo |
|---|---|---|
| ADR-01 | `TIPO_MEMORIA` numérica (`1`/`2`), padrão `1` | Pedido do time; o padrão mantém o comportamento atual e não exige Redis para desenvolver |
| ADR-02 | Checkpointer do LangGraph em vez de cliente Redis próprio | O histórico já é o estado do grafo; o checkpointer entrega persistência por `thread_id` sem código novo |
| ADR-03 | Redis Stack (`redis-stack-server`) | O `AsyncRedisSaver` depende de RedisJSON e RediSearch |
| ADR-04 | TTL via parâmetro do saver, em dias no `.env` | Suporte nativo; dias são mais legíveis que minutos para quem opera |
| ADR-05 | Expiração deslizante ligada por padrão | Evita perder contexto de conversas ativas |
| ADR-06 | `noeviction` no Redis | Falhar de forma visível em vez de apagar conversas silenciosamente |
| ADR-07 | Dependência como extra opcional | Quem usa só memória em processo não instala `redis`, `redisvl` e `numpy` |
| ADR-08 | Fail fast na inicialização | Evita subir "funcionando" com a memória errada |

---

## 13. Evoluções previstas

| Item | Descrição |
|---|---|
| `DELETE /v1/sessions/{id}` | Exclusão do histórico por sessão (LGPD); recomendado junto com esta entrega |
| Limite do armazenado | Podar mensagens antigas do estado para limitar o crescimento por sessão |
| Redis gerenciado | Autenticação, TLS (`rediss://`), alta disponibilidade (Sentinel/Cluster) |
| Métricas | Uso de memória do Redis, número de sessões ativas e latência do checkpointer |
