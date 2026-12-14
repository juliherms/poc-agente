"""Divisão do contrato em trechos (usa o `data/ContratoCartoes.md` real)."""

import re

import pytest
from tests.conftest import CONTRATO

from card_agent.rag.divisor import contar_tokens, dividir_documento, normalizar
from card_agent.rag.modelos import TrechoDividido

LIMITE = 700
SOBREPOSICAO = 100


@pytest.fixture(scope="module")
def trechos() -> list[TrechoDividido]:
    texto = CONTRATO.read_text(encoding="utf-8")
    return dividir_documento(texto, chunk_tokens=LIMITE, sobreposicao=SOBREPOSICAO)


class TestDivisorDeDocumento:
    def test_quantidade_de_trechos_plausivel(self, trechos: list[TrechoDividido]) -> None:
        assert 40 <= len(trechos) <= 150

    def test_nenhum_trecho_acima_do_limite(self, trechos: list[TrechoDividido]) -> None:
        assert max(contar_tokens(t.conteudo) for t in trechos) <= LIMITE

    def test_sem_carriage_return_e_sem_trechos_vazios(self, trechos: list[TrechoDividido]) -> None:
        assert all("\r" not in t.conteudo and t.conteudo.strip() for t in trechos)

    def test_capa_descartada(self, trechos: list[TrechoDividido]) -> None:
        assert not any(t.secao.strip() == "BANCO DO BRASIL S.A." for t in trechos)

    def test_ordem_estritamente_crescente(self, trechos: list[TrechoDividido]) -> None:
        ordens = [t.ordem for t in trechos]
        assert ordens == sorted(set(ordens))
        assert ordens == list(range(len(trechos)))

    def test_partes_sumario_contrato_e_anexo(self, trechos: list[TrechoDividido]) -> None:
        partes = [t.parte for t in trechos]
        assert set(partes) == {"sumario", "contrato", "anexo"}
        # A ordem das partes acompanha o documento: sumário → contrato → anexo.
        assert partes == sorted(partes, key=["sumario", "contrato", "anexo"].index)
        primeira_definicoes = next(t for t in trechos if t.secao.startswith("I. DEFINI"))
        assert primeira_definicoes.parte == "contrato"
        assert all(t.parte == "sumario" for t in trechos if t.ordem < primeira_definicoes.ordem)

    def test_clausulas_de_anuidade_na_secao_viii(self, trechos: list[TrechoDividido]) -> None:
        secao = [t for t in trechos if t.secao.startswith("VIII.")]
        clausulas = {c for t in secao for c in t.clausulas}
        assert {"8.1", "8.2", "8.3", "8.4"} <= clausulas

    def test_clausula_9_6_existe_e_nao_e_cortada(self, trechos: list[TrechoDividido]) -> None:
        trecho = next(t for t in trechos if "9.6" in t.clausulas)
        assert trecho.secao.startswith("IX.")
        linha = next(linha for linha in trecho.conteudo.split("\n") if linha.startswith("9.6 "))
        original = CONTRATO.read_text(encoding="utf-8").replace("\r\n", "\n")
        assert linha in original  # a cláusula inteira, em uma só unidade

    def test_clausula_aninhada_3_21_1_extraida(self, trechos: list[TrechoDividido]) -> None:
        assert any("3.21.1" in t.clausulas for t in trechos)

    def test_determinismo(self) -> None:
        texto = CONTRATO.read_text(encoding="utf-8")
        a = dividir_documento(texto, chunk_tokens=LIMITE, sobreposicao=SOBREPOSICAO)
        b = dividir_documento(texto, chunk_tokens=LIMITE, sobreposicao=SOBREPOSICAO)
        assert a == b

    def test_anexo_traz_linhas_da_tabela_como_texto(self, trechos: list[TrechoDividido]) -> None:
        anexo = " ".join(t.conteudo for t in trechos if t.parte == "anexo")
        assert "|" not in anexo.replace("||", "")  # sem sintaxe de tabela Markdown
        assert "Habilita" in anexo and "OUROCARD" in anexo


class TestDivisorComTextoSintetico:
    def test_unidade_maior_que_o_limite_e_dividida_por_sentencas(self) -> None:
        sentencas = [f"Esta é a sentença número {i} sobre a anuidade do cartão." for i in range(60)]
        texto = "## I. TESTE\n- 1.1 " + " ".join(sentencas)
        trechos = dividir_documento(texto, chunk_tokens=100, sobreposicao=20)
        assert len(trechos) > 1
        assert all(contar_tokens(t.conteudo) <= 100 for t in trechos)
        assert all(t.clausulas == ("1.1",) for t in trechos)

    def test_sobreposicao_repete_a_ultima_unidade(self) -> None:
        unidades = [
            f"- 2.{i} Cláusula curta número {i} do contrato de teste." for i in range(1, 40)
        ]
        texto = "## II. OUTRA\n" + "\n".join(unidades)
        trechos = dividir_documento(texto, chunk_tokens=100, sobreposicao=30)
        assert len(trechos) > 1
        ultima_do_primeiro = trechos[0].conteudo.split("\n")[-1]
        assert ultima_do_primeiro in trechos[1].conteudo.split("\n")

    def test_sem_sobreposicao_nao_repete(self) -> None:
        unidades = [
            f"- 2.{i} Cláusula curta número {i} do contrato de teste." for i in range(1, 40)
        ]
        texto = "## II. OUTRA\n" + "\n".join(unidades)
        trechos = dividir_documento(texto, chunk_tokens=100, sobreposicao=0)
        linhas = [linha for t in trechos for linha in t.conteudo.split("\n")]
        assert len(linhas) == len(set(linhas)) == 39

    def test_secao_sem_corpo_util_e_descartada(self) -> None:
        texto = (
            "## CAPA\n\n## I. CONTEÚDO\n- 1.1 Texto com conteúdo suficiente para ser mantido aqui."
        )
        assert [t.secao for t in dividir_documento(texto)] == ["I. CONTEÚDO"]

    def test_normaliza_bom_e_crlf(self) -> None:
        texto = "﻿## I. A\r\n- 1.1 Texto de teste com tamanho suficiente para a seção.\r\n"
        assert (
            normalizar(texto)
            == "## I. A\n- 1.1 Texto de teste com tamanho suficiente para a seção."
        )


class TestMetadadosDeTrecho:
    def test_tokens_coerentes_com_tiktoken(self, trechos: list[TrechoDividido]) -> None:
        assert all(t.tokens == contar_tokens(t.conteudo) for t in trechos)

    def test_cabecalho_contextual_so_no_texto_de_embedding(
        self, trechos: list[TrechoDividido]
    ) -> None:
        trecho = next(t for t in trechos if t.secao.startswith("VIII."))
        assert trecho.texto_embedding == f"contrato | {trecho.secao}\n{trecho.conteudo}"
        assert not trecho.conteudo.startswith("contrato |")

    def test_clausulas_pertencem_ao_conteudo(self, trechos: list[TrechoDividido]) -> None:
        for trecho in trechos:
            for clausula in trecho.clausulas:
                assert re.search(rf"(^|\n){re.escape(clausula)}\s", trecho.conteudo)
