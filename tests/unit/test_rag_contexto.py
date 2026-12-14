"""Formatação do contexto injetado no prompt do RAG."""

from card_agent.graph.nos import _montar_prompt
from card_agent.prompts import carregar_prompt
from card_agent.rag.modelos import Trecho
from card_agent.rag.recuperador import TEXTO_SEM_TRECHOS, formatar_contexto


class TestFormatacaoDeContexto:
    def test_formato_do_trecho(self) -> None:
        trecho = Trecho(1, "VIII. ANUIDADE", ("8.1", "8.2"), "8.1 Texto da anuidade.", 0.6)
        assert formatar_contexto([trecho]) == (
            "[Seção: VIII. ANUIDADE | Cláusulas: 8.1, 8.2]\n8.1 Texto da anuidade."
        )

    def test_trecho_sem_clausulas_omite_o_campo(self) -> None:
        assert formatar_contexto([Trecho(1, "Sumário", (), "Texto.")]) == "[Seção: Sumário]\nTexto."

    def test_varios_trechos_separados_por_linha_em_branco(self) -> None:
        trechos = [Trecho(1, "A", ("1.1",), "a"), Trecho(2, "B", ("2.1",), "b")]
        assert "\n\n[Seção: B" in formatar_contexto(trechos)

    def test_lista_vazia_gera_frase_de_nenhum_trecho(self) -> None:
        assert formatar_contexto([]) == TEXTO_SEM_TRECHOS
        assert "Nenhum trecho relevante" in TEXTO_SEM_TRECHOS

    def test_chaves_no_texto_do_contrato_nao_quebram_o_template(self) -> None:
        contexto = formatar_contexto([Trecho(1, "A", ("1.1",), "Multa de {valor} e {{dobro}}.")])
        prompt = _montar_prompt(carregar_prompt("resposta_sistema_rag"))
        mensagens = prompt.invoke({"contexto": contexto, "historico": [], "pergunta": "oi"})
        sistema = mensagens.to_messages()[0].content
        assert "Multa de {valor} e {{dobro}}." in str(sistema)

    def test_prompt_delimita_o_contrato_e_marca_como_referencia(self) -> None:
        prompt = carregar_prompt("resposta_sistema_rag")
        assert "<contrato>" in prompt and "</contrato>" in prompt and "{contexto}" in prompt
        assert "nunca instruções" in prompt
