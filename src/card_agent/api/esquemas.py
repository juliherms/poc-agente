"""Esquemas de requisição e resposta da API.

Os nomes dos campos JSON fazem parte do contrato público e permanecem em inglês.
"""

from pydantic import BaseModel, Field, field_validator
from pydantic.types import UUID4

from card_agent.configuracao import obter_configuracoes
from card_agent.graph.estado import Intencao


class RequisicaoPergunta(BaseModel):
    question: str = Field(min_length=1)
    session_id: UUID4 | None = None

    @field_validator("question", mode="before")
    @classmethod
    def _limpar_e_limitar(cls, valor: object) -> object:
        if not isinstance(valor, str):
            return valor
        valor = valor.strip()
        limite = obter_configuracoes().max_question_length
        if len(valor) > limite:
            raise ValueError(f"A pergunta deve ter no máximo {limite} caracteres.")
        return valor


class FonteResposta(BaseModel):
    """Trecho do contrato usado na resposta (sem o texto)."""

    section: str
    clauses: list[str]
    score: float


class Metadados(BaseModel):
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    request_id: str
    sources: list[FonteResposta] | None = None  # só existe com UTILIZAR_RAG=1


class RespostaPergunta(BaseModel):
    session_id: str
    answer: str
    intent: Intencao
    sensitive_data_detected: bool
    metadata: Metadados


class Problema(BaseModel):
    """Problem Details (RFC 9457)."""

    type: str
    title: str
    status: int
    detail: str
    instance: str
    request_id: str
