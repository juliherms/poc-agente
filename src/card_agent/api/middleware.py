"""Middleware de contexto da requisição: `request_id` e log de acesso."""

import time
import uuid
from collections.abc import Awaitable, Callable

import structlog
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

_log = structlog.get_logger("acesso")


class MiddlewareContextoRequisicao(BaseHTTPMiddleware):
    async def dispatch(
        self, requisicao: Request, proxima: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        id_requisicao = str(uuid.uuid4())
        requisicao.state.request_id = id_requisicao
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=id_requisicao)
        inicio = time.perf_counter()
        try:
            resposta = await proxima(requisicao)
        finally:
            latencia_ms = int((time.perf_counter() - inicio) * 1000)
            _log.info(
                "requisicao_concluida",
                metodo=requisicao.method,
                caminho=requisicao.url.path,
                latency_ms=latencia_ms,
            )
        resposta.headers["X-Request-ID"] = id_requisicao
        return resposta
