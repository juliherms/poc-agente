"""Grafo com e sem RAG (LLM, embeddings e repositório falsos)."""

from collections.abc import Callable
from typing import Any

import pytest
from tests.conftest import DIMENSOES_TESTE, LLMFalso
from tests.rag.dubles import EmbeddingsPorPalavras, RecuperadorFalso, RepositorioEmMemoria, ingerir

from card_agent.configuracao import Configuracoes
from card_agent.graph.construtor import construir_grafo
from card_agent.graph.entrada import montar_entrada
from card_agent.prompts import TEMPLATE_FALLBACK, TEMPLATE_RECUSA, carregar_prompt
from card_agent.rag.modelos import Trecho

TRECHO_ANUIDADE = Trecho(
    id=7,
    secao="VIII. ANUIDADE E TARIFAS DE SERVIÇOS",
    clausulas=("8.1", "8.2"),
    conteudo="8.1 TEXTO-UNICO-DA-CLAUSULA a anuidade é cobrada em parcelas.",
    score=0.61,
)


async def _invocar(grafo: Any, pergunta: str, sessao: str = "s1") -> dict[str, Any]:
    return await grafo.ainvoke(  # type: ignore[no-any-return]
        montar_entrada(pergunta), config={"configurable": {"thread_id": sessao}}
    )


def _grafo(
    config: Configuracoes,
    classificador: Any,
    respostas: list[str],
    recuperador: Any | None,
) -> tuple[Any, LLMFalso]:
    llm = LLMFalso(respostas)
    grafo = construir_grafo(
        config,
        modelo_resposta=llm.como_runnable(),
        classificador=classificador,
        recuperador=recuperador,
    )
    return grafo, llm


class TestGrafoSemRag:
    async def test_grafo_nao_tem_o_no_de_recuperacao(
        self, config: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        grafo, _ = _grafo(config, fabricar_classificador("card_question"), ["ok"], None)
        assert "recuperar_contexto" not in grafo.get_graph().nodes

    async def test_prompt_e_o_atual_e_nada_e_consultado(
        self, config: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        embeddings, repo = EmbeddingsPorPalavras(), RepositorioEmMemoria()
        grafo, llm = _grafo(config, fabricar_classificador("card_question"), ["Resposta."], None)
        resultado = await _invocar(grafo, "O que é anuidade?")
        assert llm.prompts_recebidos[0].startswith(carregar_prompt("resposta_sistema"))
        assert "<contrato>" not in llm.prompts_recebidos[0]
        assert "trechos_ids" not in resultado and "fontes" not in resultado
        assert embeddings.chamadas_consultas == 0 and repo.chamadas == []


class TestGrafoComRag:
    async def test_card_question_chama_o_recuperador_e_injeta_o_contexto(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        recuperador = RecuperadorFalso([TRECHO_ANUIDADE])
        grafo, llm = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Conforme a cláusula 8.1."],
            recuperador,
        )
        resultado = await _invocar(grafo, "Como a anuidade é cobrada?")
        assert len(recuperador.consultas) == 1
        assert "TEXTO-UNICO-DA-CLAUSULA" in llm.prompts_recebidos[0]
        assert (
            "[Seção: VIII. ANUIDADE E TARIFAS DE SERVIÇOS | Cláusulas: 8.1, 8.2]"
            in llm.prompts_recebidos[0]
        )
        assert resultado["fontes"] == [
            {"secao": TRECHO_ANUIDADE.secao, "clausulas": ["8.1", "8.2"], "score": 0.61}
        ]
        assert resultado["erros_validacao"] == []

    @pytest.mark.parametrize("intencao", ["ambiguous", "out_of_scope", "unsafe"])
    async def test_outras_intencoes_nao_consultam_o_rag(
        self,
        config_rag: Configuracoes,
        fabricar_classificador: Callable[[str], Any],
        intencao: str,
    ) -> None:
        embeddings, repo = EmbeddingsPorPalavras(DIMENSOES_TESTE), RepositorioEmMemoria()
        rag = await ingerir(config_rag, repo, embeddings)
        embeddings.chamadas_consultas, repo.chamadas = 0, []
        grafo, _ = _grafo(config_rag, fabricar_classificador(intencao), ["x"], rag.recuperador)
        await _invocar(grafo, "Qual a capital da França?")
        assert embeddings.chamadas_consultas == 0
        assert "buscar" not in repo.chamadas and "obter_trechos" not in repo.chamadas

    async def test_sem_trechos_o_prompt_diz_que_nao_ha_contexto(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        grafo, llm = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Não consta."],
            RecuperadorFalso([]),
        )
        resultado = await _invocar(grafo, "Qual a taxa de saque no exterior?")
        assert "Nenhum trecho relevante" in llm.prompts_recebidos[0]
        assert resultado["fontes"] == []

    async def test_retry_reutiliza_os_trechos_sem_novo_embedding(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        embeddings, repo = EmbeddingsPorPalavras(DIMENSOES_TESTE), RepositorioEmMemoria()
        rag = await ingerir(config_rag, repo, embeddings)
        embeddings.chamadas_consultas = 0
        grafo, llm = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Veja a cláusula 99.9.", "Resposta sem citação alguma."],
            rag.recuperador,
        )
        resultado = await _invocar(grafo, "anuidade")
        assert resultado["tentativas"] == 2 and resultado["erros_validacao"] == []
        assert embeddings.chamadas_consultas == 1
        assert len(llm.prompts_recebidos) == 2

    async def test_citacao_inexistente_reprova_e_cai_no_fallback(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        grafo, _ = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Conforme a cláusula 99.9, é isento."],
            RecuperadorFalso([TRECHO_ANUIDADE]),
        )
        resultado = await _invocar(grafo, "A anuidade é isenta?")
        assert resultado["resposta"] == TEMPLATE_FALLBACK
        assert resultado["tentativas"] == config_rag.max_answer_attempts

    async def test_texto_dos_trechos_fica_fora_do_estado_e_do_historico(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        grafo, _ = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Conforme a cláusula 8.1."],
            RecuperadorFalso([TRECHO_ANUIDADE]),
        )
        await _invocar(grafo, "Como a anuidade é cobrada?", "s-estado")
        cfg = {"configurable": {"thread_id": "s-estado"}}
        historico = [str(e.values) async for e in grafo.aget_state_history(cfg)]
        assert historico and not any("TEXTO-UNICO-DA-CLAUSULA" in h for h in historico)
        atual = (await grafo.aget_state(cfg)).values
        assert atual["trechos_ids"] == [7]
        assert all("TEXTO-UNICO" not in str(m.content) for m in atual["messages"])

    async def test_pergunta_com_pan_chega_mascarada_ao_embedder(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        embeddings, repo = EmbeddingsPorPalavras(DIMENSOES_TESTE), RepositorioEmMemoria()
        rag = await ingerir(config_rag, repo, embeddings)
        grafo, llm = _grafo(
            config_rag, fabricar_classificador("card_question"), ["Resposta."], rag.recuperador
        )
        await _invocar(grafo, "Meu cartão 4111 1111 1111 1111 foi recusado")
        assert embeddings.textos_consultas
        assert all("4111 1111 1111 1111" not in t for t in embeddings.textos_consultas)
        assert "**** **** **** 1111" in embeddings.textos_consultas[0]
        assert "4111 1111 1111 1111" not in llm.prompts_recebidos[0]

    async def test_falha_do_postgres_segue_sem_contexto(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        embeddings, repo = EmbeddingsPorPalavras(DIMENSOES_TESTE), RepositorioEmMemoria()
        rag = await ingerir(config_rag, repo, embeddings)
        repo.falhar_busca = repo.falhar_obter = True
        grafo, llm = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Consulte o app."],
            rag.recuperador,
        )
        resultado = await _invocar(grafo, "Como funciona a anuidade?")
        assert "Nenhum trecho relevante" in llm.prompts_recebidos[0]
        assert resultado["resposta"] == "Consulte o app."

    async def test_pergunta_de_acompanhamento_inclui_a_anterior_na_consulta(
        self, config_rag: Configuracoes, fabricar_classificador: Callable[[str], Any]
    ) -> None:
        recuperador = RecuperadorFalso([TRECHO_ANUIDADE])
        grafo, _ = _grafo(
            config_rag,
            fabricar_classificador("card_question"),
            ["Conforme a cláusula 8.1."],
            recuperador,
        )
        await _invocar(grafo, "Como funciona o pagamento da fatura?", "s-seg")
        await _invocar(grafo, "E por débito automático?", "s-seg")
        assert recuperador.consultas[0][1] is None
        assert recuperador.consultas[1] == (
            "E por débito automático?",
            "Como funciona o pagamento da fatura?",
        )

    async def test_fontes_do_turno_anterior_nao_vazam_para_o_seguinte(
        self, config_rag: Configuracoes
    ) -> None:
        from langchain_core.runnables import RunnableLambda

        from card_agent.graph.estado import ClassificacaoIntencao

        intencoes = iter(["card_question", "ambiguous"])
        classificador = RunnableLambda(
            lambda _: ClassificacaoIntencao(intencao=next(intencoes), motivo="t")  # type: ignore[arg-type]
        )
        grafo, _ = _grafo(
            config_rag,
            classificador,
            ["Conforme a cláusula 8.1."],
            RecuperadorFalso([TRECHO_ANUIDADE]),
        )
        primeiro = await _invocar(grafo, "Como a anuidade é cobrada?", "s-fontes")
        segundo = await _invocar(grafo, "Hum?", "s-fontes")
        assert primeiro["fontes"] and segundo["fontes"] == []
        assert segundo["resposta"] != TEMPLATE_RECUSA
