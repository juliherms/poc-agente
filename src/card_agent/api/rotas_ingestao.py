"""Rotas administrativas de ingestão do contrato (`/ingest/*`).

Protegidas por `X-API-Key`; ficam fora de `/v1` por não fazerem parte do contrato público.
"""

import secrets
from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from card_agent.api.erros import ErroApi
from card_agent.configuracao import Configuracoes
from card_agent.rag.modelos import (
    ArquivoAusente,
    IngestaoEmAndamento,
    RagIndisponivel,
    RegistroIngestao,
)

roteador_ingestao = APIRouter(prefix="/ingest")
_log = structlog.get_logger("ingestao")


def verificar_chave(config: Configuracoes, chave_recebida: str | None) -> None:
    """Valida o `X-API-Key` em tempo constante. Levanta `ErroApi` 403 ou 401."""
    esperada = config.ingest_api_key.get_secret_value()
    if not esperada:
        raise ErroApi(
            403,
            "ingest-disabled",
            "Ingestão desabilitada",
            "A ingestão não está habilitada neste ambiente.",
        )
    if chave_recebida is None or not secrets.compare_digest(
        chave_recebida.encode("utf-8"), esperada.encode("utf-8")
    ):
        raise ErroApi(401, "unauthorized", "Não autorizado", "Chave de API ausente ou inválida.")


def _exigir_rag(requisicao: Request, chave: str | None) -> Any:
    config: Configuracoes = requisicao.app.state.configuracoes
    verificar_chave(config, chave)
    rag = getattr(requisicao.app.state, "rag", None)
    if config.utilizar_rag == 0 or rag is None:
        raise ErroApi(
            409,
            "rag-disabled",
            "RAG desabilitado",
            "O RAG está desligado (UTILIZAR_RAG=0).",
        )
    return rag


def _iso(momento: datetime | None) -> str | None:
    return momento.strftime("%Y-%m-%dT%H:%M:%SZ") if momento else None


def _ultima(registro: RegistroIngestao) -> dict[str, Any]:
    return {
        "job_id": str(registro.id),
        "status": registro.status,
        "started_at": _iso(registro.iniciada_em),
        "finished_at": _iso(registro.concluida_em),
        "chunks": registro.total_chunks,
        "tokens": registro.total_tokens,
        "error": registro.erro,  # somente o tipo do erro
    }


@roteador_ingestao.post("/start")
async def iniciar_ingestao(
    requisicao: Request,
    force: bool = False,
    x_api_key: str | None = Header(default=None),
) -> JSONResponse:
    rag = _exigir_rag(requisicao, x_api_key)
    try:
        resultado = await rag.servico_ingestao.iniciar(forcar=force)
    except IngestaoEmAndamento:
        raise ErroApi(
            409,
            "ingest-in-progress",
            "Ingestão em andamento",
            "Já existe uma ingestão em andamento.",
        ) from None
    except ArquivoAusente:
        raise ErroApi(
            500,
            "ingest-source-missing",
            "Documento de origem indisponível",
            "O documento configurado para ingestão não foi encontrado ou não é legível.",
        ) from None
    except RagIndisponivel as erro:
        _log.error("rag_indisponivel", tipo_erro=type(erro.__cause__).__name__)
        raise ErroApi(
            503,
            "rag-unavailable",
            "Banco vetorial indisponível",
            "Não foi possível acessar o banco vetorial. Tente novamente em instantes.",
        ) from None

    if resultado.status == "skipped":
        return JSONResponse(
            {
                "job_id": str(resultado.job_id),
                "status": "skipped",
                "reason": resultado.motivo,
                "file": resultado.arquivo,
            }
        )
    return JSONResponse(
        {
            "job_id": str(resultado.job_id),
            "status": "running",
            "file": resultado.arquivo,
            "started_at": _iso(resultado.iniciada_em),
        },
        status_code=202,
    )


@roteador_ingestao.get("/status")
async def status_ingestao(
    requisicao: Request, x_api_key: str | None = Header(default=None)
) -> JSONResponse:
    rag = _exigir_rag(requisicao, x_api_key)
    try:
        status = await rag.servico_ingestao.status()
    except RagIndisponivel:
        raise ErroApi(
            503,
            "rag-unavailable",
            "Banco vetorial indisponível",
            "Não foi possível acessar o banco vetorial. Tente novamente em instantes.",
        ) from None
    ativa = status.ativa
    return JSONResponse(
        {
            "latest": _ultima(status.ultima) if status.ultima else None,
            "active": {
                "job_id": str(ativa.id),
                "file_sha256": ativa.hash_sha256,
                "embedding_model": ativa.modelo_embedding,
                "dimensions": ativa.dimensoes,
                "compatible": status.compativel,
            }
            if ativa
            else None,
        }
    )
