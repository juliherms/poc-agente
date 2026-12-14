"""Fixtures compartilhadas: configuração de teste e LLMs falsos (sem rede)."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from card_agent.configuracao import Configuracoes, obter_configuracoes
from card_agent.graph.estado import ClassificacaoIntencao


@pytest.fixture(autouse=True)
def ambiente_de_teste(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[None]:
    """Isola o ambiente: chave falsa, sem `.env` do diretório atual."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-chave-de-teste-123")
    obter_configuracoes.cache_clear()
    yield
    obter_configuracoes.cache_clear()


@pytest.fixture
def config() -> Configuracoes:
    return Configuracoes(openai_api_key="sk-chave-de-teste-123")  # type: ignore[arg-type]


class LLMFalso:
    """Modelo de resposta falso que devolve textos em sequência e registra os prompts."""

    def __init__(self, respostas: list[str]) -> None:
        self._respostas = list(respostas)
        self.prompts_recebidos: list[str] = []

    def como_runnable(self) -> RunnableLambda[Any, AIMessage]:
        def _chamar(entrada: Any) -> AIMessage:
            mensagens = entrada.to_messages()
            self.prompts_recebidos.append("\n".join(str(m.content) for m in mensagens))
            texto = self._respostas.pop(0) if len(self._respostas) > 1 else self._respostas[0]
            return AIMessage(
                content=texto,
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )

        return RunnableLambda(_chamar)


@pytest.fixture
def fabricar_classificador() -> Callable[[str], RunnableLambda[Any, ClassificacaoIntencao]]:
    def _fabricar(intencao: str) -> RunnableLambda[Any, ClassificacaoIntencao]:
        return RunnableLambda(
            lambda _: ClassificacaoIntencao(intencao=intencao, motivo="teste")  # type: ignore[arg-type]
        )

    return _fabricar


# ── RAG ────────────────────────────────────────────────────────────────────
RAIZ_PROJETO = Path(__file__).resolve().parents[1]
CONTRATO = RAIZ_PROJETO / "data" / "ContratoCartoes.md"
CHAVE_INGESTAO = "chave-de-ingestao-de-teste-123"
DIMENSOES_TESTE = 256  # menor que 1536 para deixar os testes rápidos


@pytest.fixture
def ambiente_rag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Liga o RAG por variáveis de ambiente, com embeddings pequenos e limiar zero."""
    monkeypatch.setenv("UTILIZAR_RAG", "1")
    monkeypatch.setenv("INGEST_API_KEY", CHAVE_INGESTAO)
    monkeypatch.setenv("RAG_ARQUIVO", str(CONTRATO))
    monkeypatch.setenv("EMBEDDING_DIMENSOES", str(DIMENSOES_TESTE))
    monkeypatch.setenv("RAG_SCORE_MINIMO", "0")


@pytest.fixture
def config_rag() -> Configuracoes:
    return Configuracoes(  # type: ignore[call-arg]
        openai_api_key="sk-chave-de-teste-123",
        utilizar_rag=1,
        ingest_api_key=CHAVE_INGESTAO,
        rag_arquivo=CONTRATO,
        embedding_dimensoes=DIMENSOES_TESTE,
        rag_score_minimo=0,
    )
