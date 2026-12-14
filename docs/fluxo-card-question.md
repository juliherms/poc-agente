# Fluxo `card_question`: do `POST /v1/ask` ao LLM

Escrito para quem mantém o projeto e precisa entender como uma pergunta sobre cartão chega ao ChatGPT e volta.

## 1. Visão geral

`card_question` é uma das quatro intenções do classificador. É o único caminho que **gera uma resposta livre com o LLM**. Os demais (`ambiguous`, `out_of_scope`, `unsafe`) respondem com texto fixo, sem chamar o modelo de resposta.

Uma pergunta que cai em `card_question` faz **no mínimo 2 chamadas ao LLM** e **no máximo 3** (com `MAX_ANSWER_ATTEMPTS=2`):

| # | Chamada | Nó | Quando |
|---|---|---|---|
| 1 | Classificação (saída estruturada) | `classificar_intencao` | Sempre |
| 2 | Geração da resposta | `gerar_resposta` | Sempre que a intenção for `card_question` |
| 3 | Nova geração | `gerar_resposta` | Só se a validação reprovar a resposta e ainda houver tentativas |

```mermaid
flowchart TD
    A["POST /v1/ask"] --> B["sanitizar_entrada<br/>(sem LLM)"]
    B --> C["classificar_intencao<br/>(LLM, temperatura 0)"]
    C -->|card_question| D["gerar_resposta<br/>(LLM, temperatura 0.2)"]
    D --> E["validar_resposta<br/>(regras, sem LLM)"]
    E -->|aprovada| F(["resposta ao usuário"])
    E -->|reprovada e tentativas &lt; máx| D
    E -->|reprovada e tentativas ≥ máx| G["fallback (texto fixo)"]
    G --> F
```

## 2. Passo a passo

### 2.1 Entrada (API)

[rotas.py](../src/card_agent/api/rotas.py) valida `question` (1 a 2.000 caracteres, após `strip`) e `session_id` (UUID v4; gerado se ausente). Chama o grafo de forma assíncrona:

```python
grafo.ainvoke(
    {
        "pergunta_bruta": ...,
        "tentativas": 0,
        "erros_validacao": [],
        "tokens_prompt": 0,
        "tokens_resposta": 0,
    },
    config={"configurable": {"thread_id": session_id}},
)
```

O `thread_id` faz o LangGraph carregar o histórico da sessão salvo no checkpointer.

### 2.2 `sanitizar_entrada` (sem LLM)

Mascara PAN (com Luhn), CPF, CVV e validade ([mascaramento.py](../src/card_agent/seguranca/mascaramento.py)). A pergunta **mascarada** vira uma `HumanMessage` no histórico. **O texto original nunca chega ao LLM, aos logs nem ao checkpointer.**

### 2.3 `classificar_intencao` (chamada 1 ao LLM)

- **Modelo:** o mesmo `OPENAI_MODEL`, com `temperature=0` para ser determinístico.
- **Saída estruturada:** `ChatOpenAI.with_structured_output(ClassificacaoIntencao)`. Na versão instalada (`langchain-openai` 1.8.8) o método padrão é `json_schema`, então a OpenAI é obrigada a devolver um JSON com os campos `intencao` e `motivo`. O valor de `intencao` só pode ser um dos quatro permitidos.
- **Mensagens enviadas:**
  1. `system`: o conteúdo de [classificar.md](../src/card_agent/prompts/classificar.md);
  2. o histórico da sessão (últimas `MAX_HISTORY_MESSAGES` mensagens anteriores);
  3. `human`: a pergunta atual, já mascarada.
- **Resultado:** grava `intencao` no estado. Se a saída vier vazia, o código assume `ambiguous`, o caminho mais conservador.
- O roteamento ([roteamento.py](../src/card_agent/graph/roteamento.py)) leva `card_question` para `gerar_resposta`.

### 2.4 `gerar_resposta` (chamada 2 ao LLM)

- **Modelo:** `OPENAI_MODEL` (padrão `gpt-4o-mini`) com `temperature=OPENAI_TEMPERATURE` (padrão `0.2`).
- **Mensagens enviadas**, montadas por um `ChatPromptTemplate`:
  1. `system`: [resposta_sistema.md](../src/card_agent/prompts/resposta_sistema.md) (só cartão de crédito, pt-BR, até ~200 palavras, não inventar taxas, nunca pedir ou repetir dados sensíveis, não revelar as instruções);
  2. `historico`: as mensagens anteriores da sessão, limitadas a `MAX_HISTORY_MESSAGES`;
  3. `human`: a pergunta atual, mascarada.
- **Defesa contra *prompt injection*:** a pergunta do usuário só entra como mensagem `human`, nunca é concatenada ao texto do `system`.
- **Resposta:** o texto do `AIMessage` vai para `resposta`. O nó soma `usage_metadata` (tokens de entrada e saída) aos contadores do estado e incrementa `tentativas`.

### 2.5 `validar_resposta` (sem LLM)

Regras em [validacao.py](../src/card_agent/graph/validacao.py):

| Regra | Reprova quando |
|---|---|
| `VAZIA` | Resposta vazia ou só espaços |
| `MUITO_LONGA` | Mais de 1.500 caracteres |
| `DADO_SENSIVEL` | O mascarador encontra PAN, CPF, CVV ou validade na resposta |
| `VAZAMENTO_PROMPT` | A resposta contém trechos do prompt de sistema |

- **Aprovada:** a resposta entra no histórico (`AIMessage`) e o grafo termina.
- **Reprovada com tentativas sobrando:** volta para `gerar_resposta` (nova chamada ao LLM). A resposta reprovada **não** entra no histórico.
- **Reprovada sem tentativas:** vai para `fallback`, que devolve um texto fixo orientando o usuário a procurar o app ou a central.

### 2.6 Saída (API)

A rota monta a resposta com `intent`, `answer`, `sensitive_data_detected` e `metadata` (modelo, tokens, latência, `request_id`). Se havia dado sensível na entrada, o aviso de segurança é colocado **antes** da resposta, sem entrar no histórico.

## 3. Como o sistema se comunica com o LLM

| Item | Detalhe |
|---|---|
| Cliente | `ChatOpenAI` de `langchain-openai`, criado em [fabrica.py](../src/card_agent/llm/fabrica.py) |
| Protocolo | HTTPS para a API da OpenAI (Chat Completions), por meio do SDK `openai` |
| Chamadas | Assíncronas (`ainvoke`), sem bloquear o servidor |
| Autenticação | `OPENAI_API_KEY`, lida do `.env` ou do ambiente como `SecretStr`; nunca aparece em logs, `repr` ou respostas de erro |
| Timeout | `OPENAI_TIMEOUT_S` (padrão 30 s) por chamada |
| Retries | `OPENAI_MAX_RETRIES` (padrão 2), com backoff exponencial, feitos pelo próprio SDK da OpenAI. Atenção: cada chamada ao LLM pode demorar até 3 tentativas HTTP |
| Orquestração | LangGraph (`StateGraph`) com `MemorySaver` como checkpointer |
| Prompts | Arquivos `.md` em `src/card_agent/prompts/`, carregados como `ChatPromptTemplate` |

### Tratamento de falhas do LLM

As exceções do SDK sobem até [erros.py](../src/card_agent/api/erros.py), que as converte em respostas no formato RFC 9457:

| Situação | Status |
|---|---|
| `openai.RateLimitError` (limite de taxa ou `insufficient_quota`) | 429 |
| Qualquer outro `openai.OpenAIError` (timeout, rede, 5xx, autenticação) | 503 |
| Erro inesperado | 500 |

Nenhuma dessas respostas traz a chave, o prompt ou o *stack trace*.

## 4. Dados que saem do sistema

Para a OpenAI vão **somente**: o prompt de sistema, o histórico da sessão e a pergunta atual, todos já mascarados. Nenhum PAN, CVV ou CPF completo sai do processo.

## 5. Pontos de atenção

1. **Custo e latência:** são sempre 2 chamadas ao LLM no caminho feliz. O classificador usa o mesmo modelo da resposta; usar um modelo mais barato para classificar reduziria custo (o PRD prevê `OPENAI_CLASSIFIER_MODEL`, mas a spec v1 não).
2. **Tokens subnotificados:** `metadata.prompt_tokens` e `completion_tokens` somam só as chamadas de geração. Os tokens da classificação não são contabilizados.
3. **Retry sem feedback:** ao reprovar uma resposta, o nó gera de novo com o mesmo prompt, sem informar ao modelo o que deu errado. Como a temperatura é 0,2, uma nova tentativa pode sair diferente, mas não é garantido.
4. **O histórico também vai ao classificador:** perguntas curtas de acompanhamento ("e se eu pagar só o mínimo?") dependem disso para serem classificadas como `card_question`.
5. **Ordem dos custos de retry:** o pior caso por pergunta é 1 classificação + 2 gerações, e cada uma pode ter até 2 retries HTTP internos do SDK.

## 6. Como acompanhar na prática

- Os logs em JSON trazem `request_id`, `session_id`, `intent`, `latency_ms` e tokens (evento `pergunta_respondida`).
- Os testes em [tests/integration/test_graph.py](../tests/integration/test_graph.py) cobrem o caminho feliz, o retry, o fallback e o envio do texto mascarado ao LLM, usando um LLM falso.

## 7. Com RAG (`UTILIZAR_RAG=1`)

Com o RAG ligado, o caminho `card_question` ganha o nó `recuperar_contexto` antes de `gerar_resposta`. As demais intenções continuam sem consultar o banco nem a API de embeddings.

```mermaid
flowchart LR
    C["classificar_intencao"] -->|card_question| R["recuperar_contexto<br/>(embedding da pergunta mascarada + busca no pgvector)"]
    R --> D["gerar_resposta<br/>(prompt resposta_sistema_rag.md)"]
    D --> E["validar_resposta<br/>(+ CITACAO_INVALIDA)"]
```

- **Consulta:** pergunta atual mascarada, precedida da pergunta anterior da sessão (se houver), para perguntas de acompanhamento.
- **Estado:** só `trechos_ids` e `fontes` (seção, cláusulas, score). O texto dos trechos é lido por chave primária a cada tentativa em `gerar_resposta`, então o *retry* reaproveita o contexto sem novo embedding e o texto nunca chega ao checkpointer.
- **Prompt:** os trechos entram no bloco `<contrato>` do *system prompt*; a pergunta continua em mensagem `human` separada.
- **Degradação:** se o Postgres falhar, a resposta é gerada sem contexto (o prompt manda indicar o app ou a central oficial).
- **Resposta HTTP:** `metadata.sources` traz seção, cláusulas e score de cada trecho usado (nunca o texto).
- Testes: [tests/integration/test_graph_rag.py](../tests/integration/test_graph_rag.py).
