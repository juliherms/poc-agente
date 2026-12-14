"""Rotas HTTP: `/v1/ask` e health checks."""

import time
import uuid

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from card_agent.api.esquemas import (
    FonteResposta,
    Metadados,
    Problema,
    RequisicaoPergunta,
    RespostaPergunta,
)
from card_agent.graph.entrada import montar_entrada
from card_agent.prompts import TEMPLATE_AVISO_DADO_SENSIVEL

roteador = APIRouter()
_log = structlog.get_logger("perguntas")


@roteador.post(
    "/v1/ask",
    response_model=RespostaPergunta,
    response_model_exclude_none=True,
    responses={
        422: {"model": Problema},
        429: {"model": Problema},
        500: {"model": Problema},
        503: {"model": Problema},
    },
)
async def perguntar(corpo: RequisicaoPergunta, requisicao: Request) -> RespostaPergunta:
    inicio = time.perf_counter()
    config = requisicao.app.state.configuracoes
    id_sessao = str(corpo.session_id or uuid.uuid4())

    resultado = await requisicao.app.state.grafo.ainvoke(
        montar_entrada(corpo.question),
        config={"configurable": {"thread_id": id_sessao}},
    )

    detectado = bool(resultado.get("dados_sensiveis_detectados"))
    resposta = resultado["resposta"]
    if detectado:
        resposta = f"{TEMPLATE_AVISO_DADO_SENSIVEL}\n\n{resposta}"

    fontes: list[FonteResposta] | None = None
    if config.utilizar_rag == 1:
        fontes = [
            FonteResposta(section=f["secao"], clauses=f["clausulas"], score=f["score"])
            for f in resultado.get("fontes", [])
        ]

    latencia_ms = int((time.perf_counter() - inicio) * 1000)
    id_requisicao = getattr(requisicao.state, "request_id", "")
    _log.info(
        "pergunta_respondida",
        session_id=id_sessao,
        intent=resultado["intencao"],
        latency_ms=latencia_ms,
        prompt_tokens=resultado.get("tokens_prompt", 0),
        completion_tokens=resultado.get("tokens_resposta", 0),
        rag_usado=config.utilizar_rag == 1,
        trechos=len(resultado.get("fontes", [])),
    )
    return RespostaPergunta(
        session_id=id_sessao,
        answer=resposta,
        intent=resultado["intencao"],
        sensitive_data_detected=detectado,
        metadata=Metadados(
            model=config.openai_model,
            prompt_tokens=resultado.get("tokens_prompt", 0),
            completion_tokens=resultado.get("tokens_resposta", 0),
            latency_ms=latencia_ms,
            request_id=id_requisicao,
            sources=fontes,
        ),
    )


@roteador.get("/health/live")
async def vivo() -> dict[str, str]:
    return {"status": "ok"}


@roteador.get("/health/ready")
async def pronto(requisicao: Request) -> JSONResponse:
    estado = requisicao.app.state
    memoria = getattr(estado, "memoria", None)
    configuracoes = getattr(estado, "configuracoes", None)
    rag = getattr(estado, "rag", None)
    rag_saudavel = (configuracoes is not None and configuracoes.utilizar_rag == 0) or (
        rag is not None and await rag.verificar_saude()
    )
    if (
        configuracoes
        and getattr(estado, "grafo", None)
        and memoria is not None
        and await memoria.verificar_saude()
        and rag_saudavel
    ):
        return JSONResponse({"status": "ok"})
    return JSONResponse({"status": "indisponivel"}, status_code=503)
