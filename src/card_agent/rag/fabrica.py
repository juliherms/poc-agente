"""Ciclo de vida do RAG: abre o pool, valida o banco e entrega os componentes.

Com `UTILIZAR_RAG=0` nada é importado nem aberto.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from card_agent.configuracao import Configuracoes
from card_agent.rag.ingestao import ServicoIngestao
from card_agent.rag.recuperador import Recuperador
from card_agent.rag.repositorio import RepositorioContrato


@dataclass(frozen=True)
class Rag:
    repositorio: RepositorioContrato
    recuperador: Recuperador
    servico_ingestao: ServicoIngestao
    verificar_saude: Callable[[], Awaitable[bool]]


def _erro_inicializacao(causa: str) -> RuntimeError:
    # Só o tipo/causa: a mensagem original pode conter a POSTGRES_URL.
    return RuntimeError(
        "Não foi possível iniciar o RAG (UTILIZAR_RAG=1). Verifique a POSTGRES_URL e se o "
        f"PostgreSQL com pgvector está no ar (docker compose up -d postgres). Causa: {causa}"
    )


async def montar_rag(
    config: Configuracoes, repositorio: RepositorioContrato, embeddings: Any
) -> Rag:
    """Valida o banco (RF-05) e monta os componentes sobre qualquer repositório."""
    await repositorio.garantir_esquema(config.embedding_dimensoes)
    dimensao = await repositorio.dimensao_da_coluna()
    if dimensao is not None and dimensao != config.embedding_dimensoes:
        raise _erro_inicializacao(
            f"a coluna de vetores tem {dimensao} dimensões e EMBEDDING_DIMENSOES="
            f"{config.embedding_dimensoes} (recrie a coluna e reingira; ver spec §8.3)."
        )
    await repositorio.marcar_orfas_como_falhas()
    return Rag(
        repositorio=repositorio,
        recuperador=Recuperador(config, repositorio, embeddings),
        servico_ingestao=ServicoIngestao(config, repositorio, embeddings),
        verificar_saude=repositorio.verificar_saude,
    )


@asynccontextmanager
async def abrir_rag(config: Configuracoes) -> AsyncIterator[Rag | None]:
    """Entrega `None` com `UTILIZAR_RAG=0`; com `1`, o RAG pronto (ou falha na inicialização)."""
    if config.utilizar_rag == 0:
        yield None
        return

    try:
        import asyncpg  # noqa: F401
        import pgvector  # noqa: F401
    except ImportError:
        raise RuntimeError(
            'UTILIZAR_RAG=1 exige o extra do RAG: pip install -e ".[rag]".'
        ) from None

    from card_agent.rag.banco import criar_pool
    from card_agent.rag.embeddings import construir_embeddings
    from card_agent.rag.repositorio import RepositorioPostgres

    url = config.postgres_url.get_secret_value()
    try:
        await _verificar_extensao(url)
        pool = await criar_pool(url)
    except RuntimeError:
        raise
    except Exception as erro:  # noqa: BLE001
        raise _erro_inicializacao(type(erro).__name__) from None

    repositorio = RepositorioPostgres(pool)
    rag: Rag | None = None
    try:
        try:
            rag = await montar_rag(config, repositorio, construir_embeddings(config))
        except RuntimeError:
            raise
        except Exception as erro:  # noqa: BLE001
            raise _erro_inicializacao(type(erro).__name__) from None
        yield rag
    finally:
        if rag is not None:
            await rag.servico_ingestao.encerrar()
        await repositorio.fechar()


async def _verificar_extensao(url: str) -> None:
    """Falha se a extensão `vector` não estiver habilitada (ou o banco estiver fora do ar)."""
    import asyncpg

    conexao = await asyncpg.connect(url, timeout=10)
    try:
        existe = await conexao.fetchval("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
    finally:
        await conexao.close()
    if not existe:
        raise _erro_inicializacao("a extensão 'vector' não está habilitada no banco.")
