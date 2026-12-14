"""Recuperação de trechos por similaridade e formatação do contexto do prompt."""

import time
from collections.abc import Sequence
from typing import Any

import structlog

from card_agent.configuracao import Configuracoes
from card_agent.rag.modelos import Trecho
from card_agent.rag.repositorio import RepositorioContrato

_log = structlog.get_logger("rag")

TEXTO_SEM_TRECHOS = "(Nenhum trecho relevante do contrato foi encontrado para esta pergunta.)"


def formatar_contexto(trechos: Sequence[Trecho]) -> str:
    """Formata os trechos para o bloco `<contrato>` do prompt."""
    if not trechos:
        return TEXTO_SEM_TRECHOS
    blocos = []
    for trecho in trechos:
        cabecalho = f"[Seção: {trecho.secao}"
        if trecho.clausulas:
            cabecalho += f" | Cláusulas: {', '.join(trecho.clausulas)}"
        blocos.append(f"{cabecalho}]\n{trecho.conteudo}")
    return "\n\n".join(blocos)


class Recuperador:
    """Gera o embedding da consulta (já mascarada) e busca os trechos mais próximos."""

    def __init__(
        self, config: Configuracoes, repositorio: RepositorioContrato, embeddings: Any
    ) -> None:
        self._config = config
        self._repositorio = repositorio
        self._embeddings = embeddings

    async def recuperar(self, pergunta: str, pergunta_anterior: str | None = None) -> list[Trecho]:
        """Recupera até `rag_top_k` trechos com similaridade ≥ `rag_score_minimo`.

        Erros da API de embeddings propagam (viram 429/503); falhas do Postgres são
        registradas e resultam em lista vazia (resposta sem contexto).
        """
        inicio = time.perf_counter()
        consulta = f"{pergunta_anterior}\n{pergunta}" if pergunta_anterior else pergunta
        vetor = await self._embeddings.aembed_query(consulta)
        try:
            candidatos = await self._repositorio.buscar(
                vetor,
                self._config.rag_top_k,
                self._config.openai_embedding_model,
                self._config.embedding_dimensoes,
            )
        except Exception as erro:  # noqa: BLE001 - degradação deliberada (RF-22)
            _log.error("rag_busca_falhou", tipo_erro=type(erro).__name__)
            return []
        trechos = [t for t in candidatos if t.score >= self._config.rag_score_minimo]
        _log.info(
            "rag_recuperacao",
            rag_usado=True,
            trechos=len(trechos),
            scores=[round(t.score, 3) for t in trechos],
            latencia_ms=int((time.perf_counter() - inicio) * 1000),
        )
        return trechos

    async def obter_trechos(self, ids: Sequence[int]) -> list[Trecho]:
        """Texto dos trechos por chave primária (o estado do grafo guarda só os ids)."""
        try:
            return await self._repositorio.obter_trechos(ids)
        except Exception as erro:  # noqa: BLE001
            _log.error("rag_leitura_falhou", tipo_erro=type(erro).__name__)
            return []
