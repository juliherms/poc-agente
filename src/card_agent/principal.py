"""Ponto de entrada: cria o app FastAPI."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from card_agent import __version__
from card_agent.api.erros import registrar_tratadores_de_erro
from card_agent.api.middleware import MiddlewareContextoRequisicao
from card_agent.api.rotas import roteador
from card_agent.configuracao import Configuracoes, obter_configuracoes
from card_agent.grafo.construtor import construir_grafo
from card_agent.observabilidade.logs import configurar_logs


def criar_app(
    construtor_grafo: Callable[[Configuracoes], Any] = construir_grafo,
) -> FastAPI:
    """Cria o app. `construtor_grafo` permite injetar LLMs falsos nos testes."""

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
        config = obter_configuracoes()  # falha na inicialização se faltar OPENAI_API_KEY
        configurar_logs(config.log_level)
        app.state.configuracoes = config
        app.state.grafo = construtor_grafo(config)
        yield

    app = FastAPI(title="card-qa-agent", version=__version__, lifespan=ciclo_de_vida)
    app.add_middleware(MiddlewareContextoRequisicao)
    registrar_tratadores_de_erro(app)
    app.include_router(roteador)
    return app


app = criar_app()
