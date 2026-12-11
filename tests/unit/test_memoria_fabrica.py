import sys
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver

from card_agent.configuracao import Configuracoes, obter_configuracoes
from card_agent.memoria.fabrica import abrir_memoria, calcular_ttl_minutos


def _config(**extra: Any) -> Configuracoes:
    return Configuracoes(openai_api_key="sk-teste", **extra)


def test_tipo_memoria_padrao_e_1() -> None:
    config = obter_configuracoes()
    assert config.tipo_memoria == 1
    assert config.redis_ttl_dias == 30
    assert config.redis_ttl_renovar_na_leitura is True


@pytest.mark.parametrize("valor", ["3", "0", "abc", "-1"])
def test_tipo_memoria_invalido_falha_citando_a_variavel(
    monkeypatch: pytest.MonkeyPatch, valor: str
) -> None:
    monkeypatch.setenv("TIPO_MEMORIA", valor)
    with pytest.raises(RuntimeError, match="TIPO_MEMORIA"):
        obter_configuracoes()


def test_tipo_memoria_lido_do_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIPO_MEMORIA", "2")
    assert obter_configuracoes().tipo_memoria == 2


def test_ttl_em_dias_e_convertido_para_minutos() -> None:
    assert calcular_ttl_minutos(30) == 43_200
    assert calcular_ttl_minutos(1) == 1_440


def test_redis_url_nao_aparece_no_repr() -> None:
    config = _config(redis_url="redis://:segredo123@host:6379/0")
    assert "segredo123" not in repr(config)


async def test_tipo_1_usa_memory_saver_sem_tocar_no_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    # Qualquer tentativa de importar o Redis quebraria o teste.
    monkeypatch.setitem(sys.modules, "redis", None)
    monkeypatch.setitem(sys.modules, "redis.asyncio", None)
    config = _config(tipo_memoria=1, redis_url="redis://:segredo@inexistente:1/0")
    async with abrir_memoria(config) as memoria:
        assert isinstance(memoria.checkpointer, MemorySaver)
        assert await memoria.verificar_saude() is True


async def test_tipo_2_sem_extra_instalado_falha_com_mensagem_clara(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "langgraph.checkpoint.redis.aio", None)
    with pytest.raises(RuntimeError, match=r"\.\[redis\]"):
        async with abrir_memoria(_config(tipo_memoria=2)):
            pass


async def test_tipo_2_com_redis_fora_do_ar_falha_sem_vazar_a_url() -> None:
    config = _config(tipo_memoria=2, redis_url="redis://:segredo-secreto@127.0.0.1:1/0")
    with pytest.raises(RuntimeError) as info:
        async with abrir_memoria(config):
            pass
    mensagem = str(info.value)
    assert "TIPO_MEMORIA=2" in mensagem
    assert "segredo-secreto" not in mensagem
    assert "127.0.0.1" not in mensagem
