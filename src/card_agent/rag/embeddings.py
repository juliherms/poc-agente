"""Fábrica do cliente de embeddings da OpenAI."""

from langchain_openai import OpenAIEmbeddings

from card_agent.configuracao import Configuracoes


def construir_embeddings(config: Configuracoes) -> OpenAIEmbeddings:
    """Cria o `OpenAIEmbeddings`; a chave segue como `SecretStr` (nunca em log ou `repr`)."""
    return OpenAIEmbeddings(  # type: ignore[call-arg]  # aliases do pydantic (api_key, timeout)
        api_key=config.openai_api_key,
        model=config.openai_embedding_model,
        dimensions=config.embedding_dimensoes,
        timeout=config.openai_timeout_s,
        max_retries=config.openai_max_retries,
    )
