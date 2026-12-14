"""Configuração do RAG (UTILIZAR_RAG e variáveis associadas)."""

import pytest
from pydantic import ValidationError

from card_agent.configuracao import Configuracoes, obter_configuracoes


class TestConfiguracaoRag:
    def test_padrao_e_rag_desligado(self) -> None:
        assert obter_configuracoes().utilizar_rag == 0

    def test_valor_um_do_ambiente_vira_inteiro(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("UTILIZAR_RAG", "1")
        assert obter_configuracoes().utilizar_rag == 1

    @pytest.mark.parametrize("valor", ["2", "abc", "-1"])
    def test_valor_invalido_falha_citando_a_variavel(
        self, monkeypatch: pytest.MonkeyPatch, valor: str
    ) -> None:
        monkeypatch.setenv("UTILIZAR_RAG", valor)
        with pytest.raises(RuntimeError, match="UTILIZAR_RAG"):
            obter_configuracoes()

    def test_sobreposicao_maior_ou_igual_ao_limite_falha(self) -> None:
        with pytest.raises(ValidationError):
            Configuracoes(  # type: ignore[call-arg]
                openai_api_key="sk-x", rag_chunk_tokens=200, rag_chunk_sobreposicao=200
            )

    def test_chave_de_ingestao_curta_falha(self) -> None:
        with pytest.raises(ValidationError):
            Configuracoes(openai_api_key="sk-x", ingest_api_key="curta")  # type: ignore[call-arg]

    def test_chave_de_ingestao_vazia_e_permitida(self) -> None:
        config = Configuracoes(openai_api_key="sk-x")  # type: ignore[arg-type]
        assert config.ingest_api_key.get_secret_value() == ""

    def test_segredos_nao_aparecem_em_repr(self, config_rag: Configuracoes) -> None:
        texto = repr(config_rag) + str(config_rag)
        assert config_rag.ingest_api_key.get_secret_value() not in texto
        assert "card_agent_local" not in texto

    def test_limites_numericos(self) -> None:
        for campo, valor in (
            ("rag_top_k", 0),
            ("embedding_dimensoes", 3000),
            ("rag_score_minimo", 2),
        ):
            with pytest.raises(ValidationError):
                Configuracoes(openai_api_key="sk-x", **{campo: valor})  # type: ignore[arg-type]
