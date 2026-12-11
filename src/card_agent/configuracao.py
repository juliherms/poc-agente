"""Carga e validação da configuração (`.env` ou variáveis de ambiente)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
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

    app_env: str = "local"
    log_level: str = "INFO"

    @field_validator("tipo_memoria", mode="before")
    @classmethod
    def _converter_tipo_memoria(cls, valor: object) -> object:
        # Variáveis de ambiente chegam como texto; `Literal[1, 2]` não converte "2" sozinho.
        if isinstance(valor, str) and valor.strip().lstrip("-").isdigit():
            return int(valor)
        return valor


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
