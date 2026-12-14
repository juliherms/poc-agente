"""Testes com Redis Stack real. Rodar com:

docker compose up -d redis
REDIS_URL_TESTE=redis://localhost:6379/0 pytest -m redis
"""

import os
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from redis.asyncio import Redis
from redis.exceptions import ResponseError
from tests.conftest import LLMFalso

from card_agent.configuracao import Configuracoes
from card_agent.graph.construtor import construir_grafo
from card_agent.graph.entrada import montar_entrada
from card_agent.memoria.fabrica import abrir_memoria

pytestmark = pytest.mark.redis

URL_TESTE = os.environ.get("REDIS_URL_TESTE")
TRINTA_DIAS_S = 30 * 24 * 3600


@pytest.fixture(autouse=True)
def _exigir_redis() -> None:
    if not URL_TESTE:
        pytest.skip("Defina REDIS_URL_TESTE para rodar os testes com Redis real.")


def _config(**extra: Any) -> Configuracoes:
    return Configuracoes(  # type: ignore[arg-type]
        openai_api_key="sk-teste", tipo_memoria=2, redis_url=URL_TESTE, **extra
    )


async def _invocar(grafo: Any, pergunta: str, sessao: str) -> dict[str, Any]:
    return await grafo.ainvoke(  # type: ignore[no-any-return]
        montar_entrada(pergunta),
        config={"configurable": {"thread_id": sessao}},
    )


async def _chaves_da_sessao(cliente: Redis, sessao: str) -> list[bytes]:
    return [c async for c in cliente.scan_iter(match=f"*{sessao}*")]


async def _limpar(cliente: Redis, sessao: str) -> None:
    for chave in await _chaves_da_sessao(cliente, sessao):
        await cliente.delete(chave)


async def test_historico_sobrevive_a_recriacao_do_grafo(
    fabricar_classificador: Callable[[str], Any],
) -> None:
    config = _config()
    sessao = f"teste-{uuid.uuid4()}"
    classificador = fabricar_classificador("card_question")

    llm1 = LLMFalso(["Rotativo é crédito caro."])
    async with abrir_memoria(config) as memoria:
        grafo = construir_grafo(
            config,
            modelo_resposta=llm1.como_runnable(),
            classificador=classificador,
            checkpointer=memoria.checkpointer,
        )
        await _invocar(grafo, "pergunta-alfa", sessao)

    # Simula reinício: novo checkpointer e novo grafo, mesmo Redis e mesma sessão.
    llm2 = LLMFalso(["Pagando o mínimo, o resto vira rotativo."])
    async with abrir_memoria(config) as memoria:
        grafo = construir_grafo(
            config,
            modelo_resposta=llm2.como_runnable(),
            classificador=classificador,
            checkpointer=memoria.checkpointer,
        )
        await _invocar(grafo, "pergunta-bravo", sessao)
        assert "pergunta-alfa" in llm2.prompts_recebidos[0]
        assert "Rotativo é crédito caro." in llm2.prompts_recebidos[0]

        # Outra sessão não enxerga o histórico.
        outra = LLMFalso(["ok"])
        grafo_outra = construir_grafo(
            config,
            modelo_resposta=outra.como_runnable(),
            classificador=classificador,
            checkpointer=memoria.checkpointer,
        )
        await _invocar(grafo_outra, "pergunta-charlie", f"teste-{uuid.uuid4()}")
        assert "pergunta-alfa" not in outra.prompts_recebidos[0]

    async with Redis.from_url(URL_TESTE) as cliente:  # type: ignore[arg-type]
        await _limpar(cliente, sessao)


async def test_ttl_aplicado_e_configuravel(fabricar_classificador: Callable[[str], Any]) -> None:
    sessao = f"teste-{uuid.uuid4()}"
    for dias in (30, 7):
        config = _config(redis_ttl_dias=dias)
        async with abrir_memoria(config) as memoria:
            grafo = construir_grafo(
                config,
                modelo_resposta=LLMFalso(["ok"]).como_runnable(),
                classificador=fabricar_classificador("card_question"),
                checkpointer=memoria.checkpointer,
            )
            sessao_dias = f"{sessao}-{dias}"
            await _invocar(grafo, "pergunta-alfa", sessao_dias)

        async with Redis.from_url(URL_TESTE) as cliente:  # type: ignore[arg-type]
            chaves = await _chaves_da_sessao(cliente, sessao_dias)
            assert chaves
            for chave in chaves:
                ttl = await cliente.ttl(chave)
                assert 0 < ttl <= dias * 24 * 3600
            await _limpar(cliente, sessao_dias)


async def test_ttl_renovado_na_leitura(fabricar_classificador: Callable[[str], Any]) -> None:
    config = _config(redis_ttl_renovar_na_leitura=True)
    sessao = f"teste-{uuid.uuid4()}"
    async with abrir_memoria(config) as memoria:
        grafo = construir_grafo(
            config,
            modelo_resposta=LLMFalso(["ok"]).como_runnable(),
            classificador=fabricar_classificador("card_question"),
            checkpointer=memoria.checkpointer,
        )
        await _invocar(grafo, "pergunta-alfa", sessao)

        async with Redis.from_url(URL_TESTE) as cliente:  # type: ignore[arg-type]
            for chave in await _chaves_da_sessao(cliente, sessao):
                await cliente.expire(chave, 100)  # reduz o TTL manualmente

            await _invocar(grafo, "pergunta-bravo", sessao)

            # A renovação vale para o checkpoint mais recente (o que contém a conversa inteira);
            # checkpoints antigos mantêm o TTL reduzido.
            ttls = [await cliente.ttl(c) for c in await _chaves_da_sessao(cliente, sessao)]
            assert max(ttls) > 24 * 3600
            estado = await grafo.aget_state({"configurable": {"thread_id": sessao}})
            assert len(estado.values["messages"]) == 4
            await _limpar(cliente, sessao)


async def test_dado_sensivel_nao_chega_ao_redis(
    fabricar_classificador: Callable[[str], Any],
) -> None:
    config = _config()
    sessao = f"teste-{uuid.uuid4()}"
    async with abrir_memoria(config) as memoria:
        grafo = construir_grafo(
            config,
            modelo_resposta=LLMFalso(["ok"]).como_runnable(),
            classificador=fabricar_classificador("card_question"),
            checkpointer=memoria.checkpointer,
        )
        await _invocar(grafo, "Meu cartão 4111 1111 1111 1111 foi recusado", sessao)

    async with Redis.from_url(URL_TESTE) as cliente:  # type: ignore[arg-type]
        for chave in await _chaves_da_sessao(cliente, sessao):
            tipo = await cliente.type(chave)
            if tipo == b"ReJSON-RL":
                conteudo = str(await cliente.json().get(chave))
            elif tipo == b"string":
                conteudo = str(await cliente.get(chave))
            else:
                continue
            assert "4111 1111 1111 1111" not in conteudo
            assert "4111111111111111" not in conteudo
        await _limpar(cliente, sessao)


async def test_readiness_reflete_a_saude_do_redis() -> None:
    config = _config()
    async with abrir_memoria(config) as memoria:
        assert await memoria.verificar_saude() is True


async def test_texto_do_contrato_nao_vai_para_o_redis(
    fabricar_classificador: Callable[[str], Any],
) -> None:
    """Com RAG ligado, só ids e metadados das fontes são persistidos (RF-23)."""
    from tests.rag.dubles import RecuperadorFalso

    from card_agent.rag.modelos import Trecho

    texto_do_trecho = "TEXTO-SECRETO-DO-CONTRATO-QUE-NAO-PODE-IR-PARA-O-REDIS"
    recuperador = RecuperadorFalso([Trecho(3, "VIII. ANUIDADE", ("8.1",), texto_do_trecho, 0.7)])
    config = _config(utilizar_rag=1)
    sessao = f"teste-{uuid.uuid4()}"
    llm = LLMFalso(["Conforme a cláusula 8.1."])

    async with abrir_memoria(config) as memoria:
        grafo = construir_grafo(
            config,
            modelo_resposta=llm.como_runnable(),
            classificador=fabricar_classificador("card_question"),
            checkpointer=memoria.checkpointer,
            recuperador=recuperador,
        )
        await _invocar(grafo, "Como a anuidade é cobrada?", sessao)

    assert texto_do_trecho in llm.prompts_recebidos[0]  # o LLM viu o contexto...
    cliente = Redis.from_url(URL_TESTE)
    try:
        chaves = await _chaves_da_sessao(cliente, sessao)
        assert chaves
        for chave in chaves:
            try:
                valor = str(await cliente.json().get(chave))
            except ResponseError:  # chaves que não são JSON (índices) guardam só nomes de chave
                valor = str(await cliente.dump(chave))
            assert texto_do_trecho not in valor  # ...mas o Redis não
    finally:
        await _limpar(cliente, sessao)
        await cliente.aclose()
