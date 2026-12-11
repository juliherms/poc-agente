"""Escolha do backend de memória de curto prazo (histórico de conversa).

`TIPO_MEMORIA=1`: `MemorySaver` (memória do processo).
`TIPO_MEMORIA=2`: Redis Stack, com TTL, via `langgraph-checkpoint-redis`.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from card_agent.configuracao import Configuracoes

MINUTOS_POR_DIA = 24 * 60


@dataclass(frozen=True)
class Memoria:
    """Checkpointer do grafo e uma verificação de saúde do backend."""

    checkpointer: BaseCheckpointSaver[Any]
    verificar_saude: Callable[[], Awaitable[bool]]


async def _sempre_saudavel() -> bool:
    return True


def calcular_ttl_minutos(dias: int) -> int:
    return dias * MINUTOS_POR_DIA


@asynccontextmanager
async def abrir_memoria(config: Configuracoes) -> AsyncIterator[Memoria]:
    """Abre o backend escolhido e o fecha quando a aplicação encerra."""
    if config.tipo_memoria == 1:
        yield Memoria(checkpointer=MemorySaver(), verificar_saude=_sempre_saudavel)
        return

    try:
        # Importação tardia: o extra `redis` só é exigido com TIPO_MEMORIA=2.
        from langgraph.checkpoint.redis.aio import AsyncRedisSaver
        from redis.asyncio import Redis
    except ImportError:
        raise RuntimeError(
            'TIPO_MEMORIA=2 exige o extra do Redis: pip install -e ".[redis]".'
        ) from None

    cliente = Redis.from_url(config.redis_url.get_secret_value())
    ttl = {
        "default_ttl": calcular_ttl_minutos(config.redis_ttl_dias),
        "refresh_on_read": config.redis_ttl_renovar_na_leitura,
    }
    try:
        async with AsyncExitStack() as pilha:
            try:
                saver = await pilha.enter_async_context(
                    AsyncRedisSaver(redis_client=cliente, ttl=ttl)
                )
                # Cria os índices (idempotente). Falha sem conexão ou sem RediSearch/RedisJSON.
                await saver.asetup()
            except Exception as erro:  # noqa: BLE001 - qualquer falha vira erro de inicialização
                # Só o tipo do erro: a mensagem original pode conter a URL de conexão.
                raise RuntimeError(
                    "Não foi possível iniciar a memória Redis (TIPO_MEMORIA=2). Verifique se o "
                    "REDIS_URL está correto e se o servidor é um Redis Stack com RediSearch e "
                    f"RedisJSON (docker compose up -d redis). Causa: {type(erro).__name__}."
                ) from None

            async def verificar_saude() -> bool:
                try:
                    return bool(await cliente.ping())
                except Exception:  # noqa: BLE001 - qualquer falha significa não saudável
                    return False

            yield Memoria(checkpointer=saver, verificar_saude=verificar_saude)
    finally:
        await cliente.aclose()
