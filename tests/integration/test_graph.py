from collections.abc import Callable
from typing import Any

from tests.conftest import LLMFalso

from card_agent.configuracao import Configuracoes
from card_agent.graph.construtor import construir_grafo
from card_agent.graph.entrada import montar_entrada
from card_agent.prompts import TEMPLATE_ESCLARECIMENTO, TEMPLATE_FALLBACK, TEMPLATE_RECUSA


async def _invocar(grafo: Any, pergunta: str, sessao: str = "s1") -> dict[str, Any]:
    return await grafo.ainvoke(  # type: ignore[no-any-return]
        montar_entrada(pergunta),
        config={"configurable": {"thread_id": sessao}},
    )


async def test_pergunta_de_cartao_gera_resposta(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    llm = LLMFalso(["O rotativo é o crédito usado ao pagar menos que o total."])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    r = await _invocar(grafo, "O que é o crédito rotativo?")
    assert r["intencao"] == "card_question"
    assert r["resposta"].startswith("O rotativo")
    assert r["tentativas"] == 1
    assert r["tokens_prompt"] == 10 and r["tokens_resposta"] == 5


async def test_fora_do_escopo_e_unsafe_recusam_sem_chamar_llm(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    for intencao in ("out_of_scope", "unsafe"):
        llm = LLMFalso(["nunca deve ser usada"])
        grafo = construir_grafo(
            config,
            modelo_resposta=llm.como_runnable(),
            classificador=fabricar_classificador(intencao),
        )
        r = await _invocar(grafo, "Qual a capital da França?")
        assert r["resposta"] == TEMPLATE_RECUSA
        assert llm.prompts_recebidos == []


async def test_ambigua_pede_esclarecimento(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    grafo = construir_grafo(
        config,
        modelo_resposta=LLMFalso(["x"]).como_runnable(),
        classificador=fabricar_classificador("ambiguous"),
    )
    assert (await _invocar(grafo, "E o limite?"))["resposta"] == TEMPLATE_ESCLARECIMENTO


async def test_dado_sensivel_e_mascarado_antes_do_llm(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    llm = LLMFalso(["Cartões podem ser recusados por vários motivos."])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    r = await _invocar(grafo, "Meu cartão 4111 1111 1111 1111 foi recusado")
    assert r["dados_sensiveis_detectados"] is True
    enviado = "\n".join(llm.prompts_recebidos)
    assert "**** **** **** 1111" in enviado
    assert "4111 1111 1111 1111" not in enviado


async def test_retry_quando_resposta_reprovada_e_depois_aprovada(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    llm = LLMFalso(["   ", "Resposta válida sobre fatura."])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    r = await _invocar(grafo, "Como funciona a fatura?")
    assert r["resposta"] == "Resposta válida sobre fatura."
    assert r["tentativas"] == 2


async def test_fallback_apos_esgotar_tentativas(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    llm = LLMFalso(["   "])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    r = await _invocar(grafo, "Como funciona a fatura?")
    assert r["resposta"] == TEMPLATE_FALLBACK
    assert len(llm.prompts_recebidos) == config.max_answer_attempts


async def test_historico_da_sessao_chega_ao_llm(
    config: Configuracoes, fabricar_classificador: Callable[[str], Any]
) -> None:
    llm = LLMFalso(["Rotativo é crédito caro.", "Pagando o mínimo, o restante vira rotativo."])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    await _invocar(grafo, "O que é o crédito rotativo?", sessao="S1")
    await _invocar(grafo, "E se eu pagar só o mínimo?", sessao="S1")
    segundo_prompt = llm.prompts_recebidos[1]
    assert "O que é o crédito rotativo?" in segundo_prompt
    assert "Rotativo é crédito caro." in segundo_prompt
    # Outra sessão não enxerga o histórico.
    await _invocar(grafo, "E se eu pagar só o mínimo?", sessao="S2")
    assert "crédito rotativo?" not in llm.prompts_recebidos[2]


async def test_historico_enviado_ao_llm_respeita_o_limite_configurado(
    fabricar_classificador: Callable[[str], Any],
) -> None:
    config = Configuracoes(openai_api_key="sk-teste", max_history_messages=4)  # type: ignore[arg-type]
    llm = LLMFalso(["resp-alfa", "resp-bravo", "resp-charlie", "resp-delta", "resp-echo"])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    for pergunta in (
        "pergunta-alfa",
        "pergunta-bravo",
        "pergunta-charlie",
        "pergunta-delta",
        "pergunta-echo",
    ):
        await _invocar(grafo, pergunta, sessao="limite")

    quinto_prompt = llm.prompts_recebidos[4]
    # Só as 4 últimas mensagens anteriores (2 turnos) chegam ao LLM.
    for descartada in ("pergunta-alfa", "resp-alfa", "pergunta-bravo", "resp-bravo"):
        assert descartada not in quinto_prompt
    for mantida in ("pergunta-charlie", "resp-charlie", "pergunta-delta", "resp-delta"):
        assert mantida in quinto_prompt

    # O checkpointer, porém, guarda a conversa inteira (10 mensagens), sem limite nem TTL.
    estado = await grafo.aget_state({"configurable": {"thread_id": "limite"}})
    assert len(estado.values["messages"]) == 10


async def test_limite_zero_desativa_o_historico(
    fabricar_classificador: Callable[[str], Any],
) -> None:
    config = Configuracoes(openai_api_key="sk-teste", max_history_messages=0)  # type: ignore[arg-type]
    llm = LLMFalso(["resp-alfa", "resp-bravo"])
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=fabricar_classificador("card_question"),
    )
    await _invocar(grafo, "pergunta-alfa", sessao="zero")
    await _invocar(grafo, "pergunta-bravo", sessao="zero")
    assert "pergunta-alfa" not in llm.prompts_recebidos[1]
