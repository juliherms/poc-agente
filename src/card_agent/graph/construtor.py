"""Montagem do grafo LangGraph."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from card_agent.configuracao import Configuracoes
from card_agent.graph.estado import ClassificacaoIntencao, EstadoAgente
from card_agent.graph.nos import NosAgente
from card_agent.graph.roteamento import rotear_apos_validacao, rotear_por_intencao
from card_agent.llm.fabrica import construir_modelo_chat


def construir_grafo(
    config: Configuracoes,
    *,
    modelo_resposta: BaseChatModel | None = None,
    classificador: Runnable[Any, ClassificacaoIntencao] | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    recuperador: Any | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Compila o grafo. Os parâmetros opcionais permitem injetar LLMs falsos nos testes.

    `recuperador` só é informado com `UTILIZAR_RAG=1`; sem ele o grafo não tem o nó de RAG.
    """
    if modelo_resposta is None:
        modelo_resposta = construir_modelo_chat(config)
    classificador_final: Runnable[Any, ClassificacaoIntencao] = (
        classificador
        if classificador is not None
        else construir_modelo_chat(config, temperatura=0).with_structured_output(  # type: ignore[assignment]
            ClassificacaoIntencao
        )
    )

    nos = NosAgente(config, modelo_resposta, classificador_final, recuperador)
    g: StateGraph[Any, Any, Any, Any] = StateGraph(EstadoAgente)
    funcoes_dos_nos = {
        "sanitizar_entrada": nos.sanitizar_entrada,
        "classificar_intencao": nos.classificar_intencao,
        "gerar_resposta": nos.gerar_resposta,
        "validar_resposta": nos.validar_resposta,
        "pedir_esclarecimento": nos.pedir_esclarecimento,
        "recusar": nos.recusar,
        "fallback": nos.fallback,
    }
    if recuperador is not None:
        funcoes_dos_nos["recuperar_contexto"] = nos.recuperar_contexto
    for nome, funcao in funcoes_dos_nos.items():
        g.add_node(nome, funcao)  # type: ignore[call-overload]

    g.add_edge(START, "sanitizar_entrada")
    g.add_edge("sanitizar_entrada", "classificar_intencao")
    g.add_conditional_edges(
        "classificar_intencao",
        rotear_por_intencao,
        {
            "card_question": "recuperar_contexto" if recuperador is not None else "gerar_resposta",
            "ambiguous": "pedir_esclarecimento",
            "out_of_scope": "recusar",
            "unsafe": "recusar",
        },
    )
    if recuperador is not None:
        g.add_edge("recuperar_contexto", "gerar_resposta")
    g.add_edge("gerar_resposta", "validar_resposta")
    g.add_conditional_edges(
        "validar_resposta",
        lambda estado: rotear_apos_validacao(estado, config.max_answer_attempts),
        {"ok": END, "tentar_novamente": "gerar_resposta", "fallback": "fallback"},
    )
    for no in ("pedir_esclarecimento", "recusar", "fallback"):
        g.add_edge(no, END)

    # v1: memória; v1.1: Redis/Postgres.
    return g.compile(checkpointer=checkpointer or MemorySaver())
