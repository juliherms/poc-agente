"""Criação do cliente do LLM (OpenAI)."""

from langchain_openai import ChatOpenAI

from card_agent.configuracao import Configuracoes


def construir_modelo_chat(
    config: Configuracoes, *, temperatura: float | None = None
) -> ChatOpenAI:
    """Cria o `ChatOpenAI` a partir da configuração.

    A chave é passada como `SecretStr`, portanto não é exposta em logs nem em `repr`.
    """
    return ChatOpenAI(
        api_key=config.openai_api_key,
        model=config.openai_model,
        temperature=config.openai_temperature if temperatura is None else temperatura,
        timeout=config.openai_timeout_s,
        max_retries=config.openai_max_retries,
    )
