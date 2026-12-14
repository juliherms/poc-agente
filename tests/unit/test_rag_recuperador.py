"""Recuperador: consulta, limiar, top-k, mascaramento e degradação."""

from uuid import uuid4

import pytest
from tests.conftest import CONTRATO, DIMENSOES_TESTE
from tests.rag.dubles import EmbeddingsPorPalavras, RepositorioEmMemoria

from card_agent.configuracao import Configuracoes
from card_agent.graph.entrada import montar_entrada
from card_agent.rag.divisor import dividir_documento
from card_agent.rag.modelos import RegistroIngestao, TrechoDividido
from card_agent.rag.recuperador import Recuperador


async def _repositorio_populado(
    config: Configuracoes, embeddings: EmbeddingsPorPalavras
) -> RepositorioEmMemoria:
    repo = RepositorioEmMemoria()
    trechos = dividir_documento(CONTRATO.read_text(encoding="utf-8"))
    registro = RegistroIngestao(
        id=uuid4(),
        arquivo="x",
        hash_sha256="h",
        modelo_embedding=config.openai_embedding_model,
        dimensoes=config.embedding_dimensoes,
        chunk_tokens=700,
        chunk_sobreposicao=100,
    )
    await repo.criar_ingestao(registro)
    await repo.inserir_trechos(
        registro.id,
        trechos,
        await embeddings.aembed_documents([t.texto_embedding for t in trechos]),
    )
    await repo.ativar(registro.id, len(trechos), 0)
    embeddings.chamadas_documentos = 0
    return repo


@pytest.fixture
def embeddings() -> EmbeddingsPorPalavras:
    return EmbeddingsPorPalavras(DIMENSOES_TESTE)


class TestRecuperador:
    async def test_pergunta_sobre_anuidade_traz_a_secao_de_anuidade(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        trechos = await Recuperador(config_rag, repo, embeddings).recuperar("anuidade")
        # Embeddings por palavras são um ranqueador grosseiro: basta a seção estar no top-5.
        assert any(t.secao.startswith("VIII.") for t in trechos)

    async def test_trecho_mais_proximo_vem_primeiro(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = RepositorioEmMemoria()
        textos = {
            "anuidade": "A anuidade do cartão é cobrada em parcelas mensais.",
            "fatura": "A fatura vence em data escolhida pelo titular.",
            "rotativo": "O crédito rotativo incide quando o pagamento é parcial.",
        }
        registro = RegistroIngestao(
            id=uuid4(),
            arquivo="x",
            hash_sha256="h",
            modelo_embedding=config_rag.openai_embedding_model,
            dimensoes=config_rag.embedding_dimensoes,
            chunk_tokens=700,
            chunk_sobreposicao=100,
        )
        await repo.criar_ingestao(registro)
        trechos_div = [
            TrechoDividido(i, "contrato", nome.upper(), (), texto, 10)
            for i, (nome, texto) in enumerate(textos.items())
        ]
        await repo.inserir_trechos(
            registro.id, trechos_div, [embeddings.vetor(t.texto_embedding) for t in trechos_div]
        )
        await repo.ativar(registro.id, 3, 30)
        trechos = await Recuperador(config_rag, repo, embeddings).recuperar(
            "Quando a anuidade é cobrada?"
        )
        assert trechos[0].secao == "ANUIDADE"

    async def test_top_k_respeitado(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        config = config_rag.model_copy(update={"rag_top_k": 3})
        assert len(await Recuperador(config, repo, embeddings).recuperar("fatura cartão")) == 3

    async def test_trechos_abaixo_do_limiar_sao_descartados(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        config = config_rag.model_copy(update={"rag_score_minimo": 0.99})
        assert await Recuperador(config, repo, embeddings).recuperar("anuidade") == []

    async def test_consulta_junta_pergunta_anterior_e_atual(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        await Recuperador(config_rag, repo, embeddings).recuperar(
            "E por débito automático?", "Como funciona o pagamento da fatura?"
        )
        assert embeddings.textos_consultas == [
            "Como funciona o pagamento da fatura?\nE por débito automático?"
        ]

    async def test_apenas_texto_mascarado_chega_ao_embedder(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        entrada = montar_entrada("Meu cartão 4111 1111 1111 1111 foi recusado")
        await Recuperador(config_rag, repo, embeddings).recuperar(entrada["pergunta"])
        enviado = embeddings.textos_consultas[0]
        assert "4111 1111 1111 1111" not in enviado
        assert "**** **** **** 1111" in enviado

    async def test_falha_do_repositorio_devolve_lista_vazia(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        repo.falhar_busca = True
        assert await Recuperador(config_rag, repo, embeddings).recuperar("anuidade") == []

    async def test_erro_da_openai_propaga(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        embeddings.erro_consulta = TimeoutError("openai fora")
        with pytest.raises(TimeoutError):
            await Recuperador(config_rag, repo, embeddings).recuperar("anuidade")

    async def test_ingestao_de_outro_modelo_e_tratada_como_inexistente(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        config = config_rag.model_copy(update={"openai_embedding_model": "outro-modelo"})
        assert await Recuperador(config, repo, embeddings).recuperar("anuidade") == []

    async def test_obter_trechos_degrada_para_vazio_em_falha(
        self, config_rag: Configuracoes, embeddings: EmbeddingsPorPalavras
    ) -> None:
        repo = await _repositorio_populado(config_rag, embeddings)
        repo.falhar_obter = True
        assert await Recuperador(config_rag, repo, embeddings).obter_trechos([1, 2]) == []
