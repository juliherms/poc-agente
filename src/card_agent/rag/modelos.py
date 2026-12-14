"""Modelos de dados do RAG (sem dependência de banco ou de rede)."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

StatusIngestao = Literal["running", "succeeded", "failed"]


@dataclass(frozen=True)
class TrechoDividido:
    """Trecho produzido pelo divisor, ainda sem embedding."""

    ordem: int
    parte: str  # sumario | contrato | anexo
    secao: str
    clausulas: tuple[str, ...]
    conteudo: str
    tokens: int

    @property
    def texto_embedding(self) -> str:
        """Texto enviado ao modelo de embedding: o cabeçalho contextual vai só aqui."""
        return f"{self.parte} | {self.secao}\n{self.conteudo}"


@dataclass(frozen=True)
class Trecho:
    """Trecho recuperado do banco."""

    id: int
    secao: str
    clausulas: tuple[str, ...]
    conteudo: str
    score: float = 0.0


@dataclass
class RegistroIngestao:
    """Linha da tabela `ingestoes`."""

    id: UUID
    arquivo: str
    hash_sha256: str
    modelo_embedding: str
    dimensoes: int
    chunk_tokens: int
    chunk_sobreposicao: int
    status: StatusIngestao = "running"
    ativa: bool = False
    total_chunks: int | None = None
    total_tokens: int | None = None
    erro: str | None = None
    iniciada_em: datetime | None = None
    concluida_em: datetime | None = None


@dataclass(frozen=True)
class ResultadoInicio:
    """Resultado de `ServicoIngestao.iniciar`."""

    job_id: UUID
    status: Literal["running", "skipped"]
    arquivo: str
    iniciada_em: datetime | None = None
    motivo: str | None = None


@dataclass(frozen=True)
class StatusDaIngestao:
    ultima: RegistroIngestao | None
    ativa: RegistroIngestao | None
    compativel: bool = False


class ErroIngestao(Exception):
    """Erro base da ingestão."""


class IngestaoEmAndamento(ErroIngestao):
    """Já existe uma ingestão `running`."""


class ArquivoAusente(ErroIngestao):
    """`RAG_ARQUIVO` não existe ou não é legível."""


class RagIndisponivel(ErroIngestao):
    """Postgres indisponível."""


@dataclass
class Fonte:
    """Metadados de um trecho usado na resposta (sem o texto)."""

    secao: str
    clausulas: list[str] = field(default_factory=list)
    score: float = 0.0
