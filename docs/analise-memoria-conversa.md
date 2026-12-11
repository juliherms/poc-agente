# Análise: memória de conversa do agente

> **Atualização:** esta análise descreve o `MemorySaver` (`TIPO_MEMORIA=1`). Há agora um backend Redis com TTL (`TIPO_MEMORIA=2`), que resolve os itens 1 a 3 da seção 3 quando ativado. Ver `specs/2026-12-10-memoria-curto-prazo-redis.md`.

Escrito para quem mantém o projeto. Responde três perguntas: o agente guarda histórico de conversa? Qual é o limite configurado? Como validar?

## 1. Resposta curta

- **Sim.** O agente mantém histórico por sessão, em memória do processo.
- **Limite padrão: 10 mensagens** enviadas ao LLM (`MAX_HISTORY_MESSAGES=10`). Cada turno gera 2 mensagens (pergunta do usuário e resposta), então 10 mensagens equivalem a **cerca de 5 turnos**.
- Esse limite vale só para o que **vai ao modelo**. O que fica **guardado** não tem limite nem expiração.

## 2. Como funciona

| Aspecto | Comportamento | Onde |
|---|---|---|
| Armazenamento | `MemorySaver` do LangGraph, dentro do processo Python | [construtor.py](../src/card_agent/grafo/construtor.py) |
| Chave da sessão | `session_id` vira o `thread_id` do checkpointer. Se o cliente não enviar, a API gera um UUID v4 e o devolve | [rotas.py](../src/card_agent/api/rotas.py) |
| O que entra no histórico | Pergunta já **mascarada** e a resposta final. Respostas reprovadas na validação não entram. Recusa, esclarecimento e fallback entram | [nos.py](../src/card_agent/grafo/nos.py) |
| Limite aplicado | As últimas `max_history_messages` mensagens **anteriores** à pergunta atual. Com `0`, o histórico é desativado | `NosAgente._historico` em [nos.py](../src/card_agent/grafo/nos.py) |
| Quem recebe o histórico | O classificador de intenção e o gerador de resposta | [nos.py](../src/card_agent/grafo/nos.py) |
| Configuração | `MAX_HISTORY_MESSAGES` no `.env` (inteiro ≥ 0, padrão 10) | [configuracao.py](../src/card_agent/configuracao.py) |

## 3. Pontos de atenção

1. **Limite só no envio, não no armazenamento.** O `MemorySaver` acumula todas as mensagens de cada sessão e não há TTL. Em um serviço de longa duração a memória do processo cresce sem teto. A spec prevê TTL e `DELETE /v1/sessions/{id}` apenas na v1.1.
2. **Perde tudo ao reiniciar.** Reiniciar o `uvicorn` ou redeployar apaga todas as conversas.
3. **Não escala horizontalmente.** Com mais de um processo (`--workers`) ou réplica, cada um tem sua própria memória. Uma sessão que cair em outra instância "esquece" a conversa. A v1.1 prevê Redis ou Postgres.
4. **O corte é por mensagens, não por turnos.** Com número ímpar (ex.: 5), a janela pode começar numa resposta do assistente, sem a pergunta que a originou. Prefira valores pares.
5. **Só vale com o mesmo `session_id`.** Sem enviar o `session_id` retornado, cada requisição vira uma conversa nova.
6. **LGPD.** O histórico contém só texto já mascarado, mas ainda assim fica retido sem prazo e sem endpoint de exclusão.

## 4. Como validar

### 4.1 Teste automatizado (sem custo, sem OpenAI)

Já existem testes em [tests/integration/test_grafo.py](../tests/integration/test_grafo.py):

| Teste | O que prova |
|---|---|
| `test_historico_da_sessao_chega_ao_llm` | A pergunta e a resposta do turno 1 chegam ao LLM no turno 2, e outra sessão não enxerga esse histórico |
| `test_historico_enviado_ao_llm_respeita_o_limite_configurado` | Com limite 4, após 5 turnos só os turnos 3 e 4 chegam ao LLM; os turnos 1 e 2 são descartados. Também prova que o checkpointer guarda as 10 mensagens |
| `test_limite_zero_desativa_o_historico` | Com limite 0, nada do histórico é enviado |

```bash
pytest tests/integration/test_grafo.py -k "historico or limite"
```

### 4.2 Teste manual contra a API real

Requer crédito na conta OpenAI. Use um `session_id` fixo e um limite pequeno para ver o esquecimento acontecer.

1. No `.env`, defina `MAX_HISTORY_MESSAGES=2` (só o último turno é lembrado) e inicie a API.
2. Envie os quatro passos abaixo com o **mesmo** `session_id`:

```bash
S=3f8a2c1e-7b4d-4e2a-9c6f-1d2e3f4a5b6c
ask() { curl -s -X POST http://localhost:8000/v1/ask -H "Content-Type: application/json" \
  -d "{\"session_id\":\"$S\",\"question\":\"$1\"}"; echo; }

ask "Meu cartão se chama Aurora. O que é a fatura fechada?"
ask "O que é o limite de crédito?"
ask "O que é o crédito rotativo?"
ask "Qual era o nome do meu cartão que citei no início da conversa?"
```

3. Resultado esperado:
   - Com `MAX_HISTORY_MESSAGES=2`: o assistente **não** sabe o nome, porque o passo 1 já saiu da janela.
   - Repita tudo com `MAX_HISTORY_MESSAGES=10` e uma sessão nova: ele responde "Aurora".
4. Para provar que a memória é por sessão, repita o passo 4 com outro `session_id`: ele também não saberá.
5. Para provar que a memória é volátil, reinicie o `uvicorn` e repita o passo 4 com o mesmo `session_id`: ele esquece.

Limitações do teste manual:
- A resposta do modelo varia. Se o classificador marcar a pergunta do passo 4 como `ambiguous` ou `out_of_scope`, você recebe uma resposta padrão em vez de uma resposta gerada. O teste automatizado da seção 4.1 é a prova determinística.
- A resposta traz `metadata.prompt_tokens`. Em uma sessão longa, esse número deve crescer no começo e **estabilizar** quando a janela enche. É um bom indicador do limite funcionando.

## 5. Recomendações

| Prioridade | Ação |
|---|---|
| Alta | Antes de produção, trocar `MemorySaver` por Redis ou Postgres (v1.1) e definir TTL (ex.: 24 h) |
| Média | Implementar `DELETE /v1/sessions/{id}` para atender pedidos de exclusão (LGPD) |
| Média | Limitar também o armazenado (ex.: descartar mensagens antigas do estado) para evitar crescimento ilimitado de memória |
| Baixa | Usar número par em `MAX_HISTORY_MESSAGES` ou cortar por turnos completos |
