"""Carga e validação da configuração (`.env` ou variáveis de ambiente)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Configuracoes(BaseSettings):
    """Configurações da aplicação.

    Os nomes dos campos correspondem às variáveis de ambiente (contrato do `.env`).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: SecretStr  # obrigatória: falha na inicialização se ausente
    openai_model: str = "gpt-4o-mini"
    openai_temperature: float = Field(0.2, ge=0, le=2)
    openai_timeout_s: int = Field(30, gt=0)
    openai_max_retries: int = Field(2, ge=0)

    max_answer_attempts: int = Field(2, ge=1)
    max_history_messages: int = Field(10, ge=0)
    max_question_length: int = Field(2000, gt=0)

    # 1 = memória do processo (volátil); 2 = Redis (persistente, com TTL)
    tipo_memoria: Literal[1, 2] = 1
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    redis_ttl_dias: int = Field(30, ge=1)
    redis_ttl_renovar_na_leitura: bool = True

    # RAG sobre o contrato dos cartões: 0 = desligado (padrão); 1 = ligado
    utilizar_rag: Literal[0, 1] = 0
    rag_arquivo: Path = Path("data/ContratoCartoes.md")
    postgres_url: SecretStr = SecretStr(
        "postgresql://card_agent:card_agent_local@localhost:5433/card_agent"
    )
    ingest_api_key: SecretStr = SecretStr("")
    openai_embedding_model: str = "text-embedding-3-small"
    embedding_dimensoes: int = Field(1536, ge=1, le=2000)
    ingest_lote_embedding: int = Field(64, ge=1, le=256)
    rag_chunk_tokens: int = Field(700, ge=100, le=4000)
    rag_chunk_sobreposicao: int = Field(100, ge=0)
    rag_top_k: int = Field(5, ge=1, le=20)
    rag_score_minimo: float = Field(0.25, ge=0, le=1)

    app_env: str = "local"
    log_level: str = "INFO"

    @field_validator("tipo_memoria", "utilizar_rag", mode="before")
    @classmethod
    def _converter_inteiro_literal(cls, valor: object) -> object:
        # Variáveis de ambiente chegam como texto; `Literal[1, 2]` não converte "2" sozinho.
        if isinstance(valor, str) and valor.strip().lstrip("-").isdigit():
            return int(valor)
        return valor

    @model_validator(mode="after")
    def _validar_rag(self) -> "Configuracoes":
        if self.rag_chunk_sobreposicao >= self.rag_chunk_tokens:
            raise ValueError("rag_chunk_sobreposicao deve ser menor que rag_chunk_tokens")
        chave = self.ingest_api_key.get_secret_value()
        if chave and len(chave) < 16:
            raise ValueError("ingest_api_key deve ter ao menos 16 caracteres")
        return self


@lru_cache
def obter_configuracoes() -> Configuracoes:
    """Carrega as configurações, falhando com mensagem clara se algo estiver inválido."""
    try:
        return Configuracoes()
    except ValidationError as erro:
        # Só os nomes das variáveis: nunca ecoar valores (podem ser segredos).
        variaveis = sorted({str(e["loc"][0]).upper() for e in erro.errors() if e["loc"]})
        raise RuntimeError(
            "Configuração inválida ou ausente. Verifique o arquivo .env ou o ambiente "
            f"para as variáveis: {', '.join(variaveis)}."
        ) from None
