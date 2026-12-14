"""Autenticação da ingestão por X-API-Key."""

from unittest.mock import patch

import pytest
from tests.conftest import CHAVE_INGESTAO

from card_agent.api.erros import ErroApi
from card_agent.api.rotas_ingestao import verificar_chave
from card_agent.configuracao import Configuracoes


class TestAutenticacaoIngestao:
    def test_chave_correta_aceita(self, config_rag: Configuracoes) -> None:
        verificar_chave(config_rag, CHAVE_INGESTAO)

    @pytest.mark.parametrize("chave", ["errada-errada-errada", "", None])
    def test_chave_incorreta_ou_ausente_rejeitada(
        self, config_rag: Configuracoes, chave: str | None
    ) -> None:
        with pytest.raises(ErroApi) as excecao:
            verificar_chave(config_rag, chave)
        assert excecao.value.status == 401

    def test_comparacao_em_tempo_constante(self, config_rag: Configuracoes) -> None:
        with patch(
            "card_agent.api.rotas_ingestao.secrets.compare_digest", return_value=True
        ) as comparar:
            verificar_chave(config_rag, "qualquer")
        comparar.assert_called_once()

    def test_chave_vazia_na_configuracao_desabilita_o_endpoint(self) -> None:
        config = Configuracoes(openai_api_key="sk-x")  # type: ignore[arg-type]
        with pytest.raises(ErroApi) as excecao:
            verificar_chave(config, "qualquer-coisa")
        assert (excecao.value.status, excecao.value.tipo) == (403, "ingest-disabled")

    def test_chave_nao_ascii_nao_quebra(self, config_rag: Configuracoes) -> None:
        with pytest.raises(ErroApi):
            verificar_chave(config_rag, "chavé-inválida-çãõ")
