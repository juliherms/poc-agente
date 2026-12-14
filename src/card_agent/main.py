"""Ponto de entrada: cria o app FastAPI."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from fastapi import FastAPI
from langgraph.checkpoint.base import BaseCheckpointSaver

from card_agent import __version__
from card_agent.api.erros import registrar_tratadores_de_erro
from card_agent.api.middleware import MiddlewareContextoRequisicao
from card_agent.api.rotas import roteador
from card_agent.api.rotas_ingestao import roteador_ingestao
from card_agent.configuracao import Configuracoes, obter_configuracoes
from card_agent.graph.construtor import construir_grafo
from card_agent.memoria.fabrica import abrir_memoria
from card_agent.observabilidade.logs import configurar_logs
from card_agent.rag.fabrica import Rag, abrir_rag


def _construtor_padrao(
    config: Configuracoes, checkpointer: BaseCheckpointSaver[Any], rag: Rag | None = None
) -> Any:
    return construir_grafo(
        config, checkpointer=checkpointer, recuperador=rag.recuperador if rag else None
    )


def criar_app(
    construtor_grafo: Callable[..., Any] = _construtor_padrao,
    abridor_rag: Callable[[Configuracoes], AbstractAsyncContextManager[Rag | None]] = abrir_rag,
) -> FastAPI:
    """Cria o app. `construtor_grafo(config, checkpointer[, rag])` e `abridor_rag` permitem
    injetar LLMs, embeddings e repositório falsos nos testes."""

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
        config = obter_configuracoes()  # falha na inicialização se faltar OPENAI_API_KEY
        configurar_logs(config.log_level)
        app.state.configuracoes = config
        # Falha na inicialização se TIPO_MEMORIA=2 e o Redis não estiver utilizável.
        # Com UTILIZAR_RAG=1 falha também se o Postgres/pgvector não estiver utilizável.
        async with abrir_memoria(config) as memoria, abridor_rag(config) as rag:
            app.state.memoria = memoria
            app.state.rag = rag
            # Sem RAG a chamada é a de sempre (dois argumentos): o contrato não muda.
            app.state.grafo = (
                construtor_grafo(config, memoria.checkpointer)
                if rag is None
                else construtor_grafo(config, memoria.checkpointer, rag)
            )
            yield

    app = FastAPI(title="card-qa-agent", version=__version__, lifespan=ciclo_de_vida)
    app.add_middleware(MiddlewareContextoRequisicao)
    registrar_tratadores_de_erro(app)
    app.include_router(roteador)
    app.include_router(roteador_ingestao)
    return app


app = criar_app()
