"""Funções de roteamento condicional do grafo."""

from typing import Literal

from card_agent.grafo.estado import EstadoAgente, Intencao


def rotear_por_intencao(estado: EstadoAgente) -> Intencao:
    return estado["intencao"]


def rotear_apos_validacao(
    estado: EstadoAgente, max_tentativas: int
) -> Literal["ok", "tentar_novamente", "fallback"]:
    if not estado.get("erros_validacao"):
        return "ok"
    if estado.get("tentativas", 0) < max_tentativas:
        return "tentar_novamente"
    return "fallback"
