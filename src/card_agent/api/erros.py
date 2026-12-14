"""Tratamento de erros no formato RFC 9457 (Problem Details).

Nenhuma resposta de erro inclui a chave, o prompt, o stack trace nem o valor enviado
pelo usuário (que pode conter dado sensível).
"""

import openai
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as ExcecaoHTTP

from card_agent.api.esquemas import Problema


class ErroApi(Exception):
    """Erro de negócio da API, devolvido como Problem Details."""

    def __init__(self, status: int, tipo: str, titulo: str, detalhe: str) -> None:
        super().__init__(tipo)
        self.status, self.tipo, self.titulo, self.detalhe = status, tipo, titulo, detalhe


_log = structlog.get_logger("erros")
_BASE_TIPO = "https://card-qa-agent/errors"


def _problema(
    requisicao: Request, status: int, tipo: str, titulo: str, detalhe: str
) -> JSONResponse:
    corpo = Problema(
        type=f"{_BASE_TIPO}/{tipo}",
        title=titulo,
        status=status,
        detail=detalhe,
        instance=requisicao.url.path,
        request_id=getattr(requisicao.state, "request_id", ""),
    )
    return JSONResponse(
        status_code=status,
        content=corpo.model_dump(),
        media_type="application/problem+json",
    )


async def _erro_validacao(requisicao: Request, erro: Exception) -> JSONResponse:
    assert isinstance(erro, RequestValidationError)
    # Apenas campo e mensagem: nunca o valor recebido.
    detalhes = "; ".join(
        f"{'.'.join(str(p) for p in e['loc'] if p != 'body')}: {e['msg']}" for e in erro.errors()
    )
    return _problema(
        requisicao, 422, "validation-error", "Requisição inválida", detalhes or "Corpo inválido."
    )


async def _erro_limite(requisicao: Request, erro: Exception) -> JSONResponse:
    # `code` distingue `insufficient_quota` (sem crédito) de `rate_limit_exceeded`.
    _log.warning(
        "openai_limite_excedido",
        codigo_openai=getattr(erro, "code", None),
        status_openai=getattr(erro, "status_code", None),
    )
    return _problema(
        requisicao,
        429,
        "rate-limited",
        "Limite de requisições excedido",
        "Muitas requisições no momento. Tente novamente em instantes.",
    )


async def _erro_llm(requisicao: Request, erro: Exception) -> JSONResponse:
    _log.error("openai_indisponivel", tipo_erro=type(erro).__name__)
    return _problema(
        requisicao,
        503,
        "llm-unavailable",
        "Serviço de IA indisponível",
        "Não foi possível gerar a resposta no momento. Tente novamente em instantes.",
    )


async def _erro_memoria(requisicao: Request, erro: Exception) -> JSONResponse:
    _log.error("memoria_indisponivel", tipo_erro=type(erro).__name__)
    return _problema(
        requisicao,
        503,
        "memory-unavailable",
        "Memória da conversa indisponível",
        "Não foi possível acessar o histórico da conversa. Tente novamente em instantes.",
    )


async def _erro_api(requisicao: Request, erro: Exception) -> JSONResponse:
    assert isinstance(erro, ErroApi)
    return _problema(requisicao, erro.status, erro.tipo, erro.titulo, erro.detalhe)


async def _erro_http(requisicao: Request, erro: Exception) -> JSONResponse:
    assert isinstance(erro, ExcecaoHTTP)
    return _problema(
        requisicao, erro.status_code, "http-error", "Erro na requisição", str(erro.detail)
    )


async def _erro_interno(requisicao: Request, erro: Exception) -> JSONResponse:
    _log.error("erro_interno", tipo_erro=type(erro).__name__)
    return _problema(
        requisicao, 500, "internal-error", "Erro interno", "Ocorreu um erro inesperado."
    )


def registrar_tratadores_de_erro(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _erro_validacao)
    app.add_exception_handler(ErroApi, _erro_api)
    app.add_exception_handler(ExcecaoHTTP, _erro_http)
    app.add_exception_handler(openai.RateLimitError, _erro_limite)
    app.add_exception_handler(openai.OpenAIError, _erro_llm)
    try:
        from redis.exceptions import RedisError
    except ImportError:  # extra `redis` não instalado: não há erro de Redis a tratar
        pass
    else:
        app.add_exception_handler(RedisError, _erro_memoria)
    app.add_exception_handler(Exception, _erro_interno)
