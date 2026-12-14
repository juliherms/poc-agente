"""Pool asyncpg com o tipo `vector` registrado."""

from typing import Any


async def criar_pool(url: str, *, schema: str | None = None) -> Any:
    """Cria o pool. Importação tardia: `asyncpg` e `pgvector` fazem parte do extra `rag`."""
    import asyncpg
    from pgvector.asyncpg import register_vector

    async def _iniciar_conexao(conexao: Any) -> None:
        await register_vector(conexao)

    servidor: dict[str, str] = {"search_path": f"{schema}, public"} if schema else {}
    return await asyncpg.create_pool(
        url,
        min_size=1,
        max_size=5,
        init=_iniciar_conexao,
        server_settings=servidor or None,
        command_timeout=30,
    )
