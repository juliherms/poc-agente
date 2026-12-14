"""Fixtures compartilhadas: configuração de teste e LLMs falsos (sem rede)."""

from collections.abc import Callable, Iterator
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
                content=texto, usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
            )

        return RunnableLambda(_chamar)


@pytest.fixture
def fabricar_classificador() -> Callable[[str], RunnableLambda[Any, ClassificacaoIntencao]]:
    def _fabricar(intencao: str) -> RunnableLambda[Any, ClassificacaoIntencao]:
        return RunnableLambda(
            lambda _: ClassificacaoIntencao(intencao=intencao, motivo="teste")  # type: ignore[arg-type]
        )

    return _fabricar
