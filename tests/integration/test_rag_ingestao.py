"""Serviço de ingestão sobre dublês (sem Postgres e sem OpenAI)."""

import asyncio
import threading
from uuid import uuid4

import pytest
from tests.conftest import CONTRATO, DIMENSOES_TESTE
from tests.rag.dubles import EmbeddingsPorPalavras, RepositorioEmMemoria, ingerir

from card_agent.configuracao import Configuracoes
from card_agent.rag.divisor import dividir_documento
from card_agent.rag.fabrica import montar_rag
from card_agent.rag.modelos import ArquivoAusente, IngestaoEmAndamento, RegistroIngestao


@pytest.fixture
def embeddings() -> EmbeddingsPorPalavras:
    return EmbeddingsPorPalavras(DIMENSOES_TESTE)


@pytest.fixture
def repo() -> RepositorioEmMemoria:
    return RepositorioEmMemoria()


def _total_esperado(config: Configuracoes) -> int:
    texto = CONTRATO.read_text(encoding="utf-8")
    return len(
        dividir_documento(
            texto, chunk_tokens=config.rag_chunk_tokens, sobreposicao=config.rag_chunk_sobreposicao
        )
    )


class TestServicoIngestao:
    async def test_fluxo_feliz_grava_trechos_e_ativa_a_ingestao(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        await ingerir(config_rag, repo, embeddings)
        ativa = await repo.obter_ativa()
        assert ativa is not None and ativa.status == "succeeded"
        assert ativa.total_chunks == len(repo.linhas) == _total_esperado(config_rag)
        assert (ativa.modelo_embedding, ativa.dimensoes) == (
            "text-embedding-3-small",
            DIMENSOES_TESTE,
        )

    async def test_lotes_respeitam_o_tamanho_configurado(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        config = config_rag.model_copy(update={"ingest_lote_embedding": 20})
        await ingerir(config, repo, embeddings)
        assert max(embeddings.tamanhos_lotes) <= 20
        assert sum(embeddings.tamanhos_lotes) == _total_esperado(config)
        assert len(embeddings.tamanhos_lotes) > 1

    async def test_texto_de_embedding_leva_o_cabecalho_contextual(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        await ingerir(config_rag, repo, embeddings)
        assert all(" | " in t.split("\n")[0] for t in embeddings.textos_documentos)
        assert all(
            not linha[2].conteudo.startswith(("contrato |", "sumario |")) for linha in repo.linhas
        )

    async def test_falha_no_embedding_mantem_a_versao_anterior(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        config = config_rag.model_copy(update={"ingest_lote_embedding": 20})
        rag = await ingerir(config, repo, embeddings)
        anterior = await repo.obter_ativa()
        assert anterior is not None
        linhas_antes = len(repo.linhas)

        embeddings.falhar_no_lote = embeddings.chamadas_documentos + 3  # no meio da ingestão
        await rag.servico_ingestao.iniciar(forcar=True)
        await rag.servico_ingestao.aguardar()

        ultima = await repo.obter_ultima()
        assert ultima is not None and ultima.status == "failed" and ultima.erro == "RuntimeError"
        ativa = await repo.obter_ativa()
        assert ativa is not None and ativa.id == anterior.id
        assert len(repo.linhas) == linhas_antes
        assert {linha[1] for linha in repo.linhas} == {anterior.id}

    async def test_falha_ao_gravar_mantem_a_versao_anterior_sem_parciais(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        rag = await ingerir(config_rag, repo, embeddings)
        anterior = await repo.obter_ativa()
        assert anterior is not None
        repo.falhar_inserir = True
        await rag.servico_ingestao.iniciar(forcar=True)
        await rag.servico_ingestao.aguardar()
        ultima = await repo.obter_ultima()
        assert ultima is not None and (ultima.status, ultima.erro) == ("failed", "OSError")
        assert {linha[1] for linha in repo.linhas} == {anterior.id}
        ativa = await repo.obter_ativa()
        assert ativa is not None and ativa.id == anterior.id

    async def test_troca_atomica_buscas_veem_a_versao_antiga_durante_a_ingestao(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        rag = await ingerir(config_rag, repo, embeddings)
        antiga = await repo.obter_ativa()
        assert antiga is not None

        embeddings.portao = threading.Event()
        resultado = await rag.servico_ingestao.iniciar(forcar=True)
        await asyncio.sleep(0.05)  # a nova ingestão está "running", presa nos embeddings
        durante = await rag.recuperador.recuperar("anuidade")
        assert durante, "a busca não pode ver base vazia durante a reingestão"
        assert (await repo.obter_ativa()) is not None
        assert (await repo.obter_ativa()).id == antiga.id  # type: ignore[union-attr]

        embeddings.portao.set()
        await rag.servico_ingestao.aguardar()
        ativa = await repo.obter_ativa()
        assert ativa is not None and ativa.id == resultado.job_id
        assert len(repo.linhas) == _total_esperado(config_rag)  # sem duplicatas

    async def test_segunda_ingestao_simultanea_e_rejeitada(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        rag = await montar_rag(config_rag, repo, embeddings)
        embeddings.portao = threading.Event()
        await rag.servico_ingestao.iniciar()
        with pytest.raises(IngestaoEmAndamento):
            await rag.servico_ingestao.iniciar(forcar=True)
        embeddings.portao.set()
        await rag.servico_ingestao.aguardar()

    async def test_mesmo_hash_e_parametros_vira_skipped_sem_embeddings(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        rag = await ingerir(config_rag, repo, embeddings)
        chamadas = embeddings.chamadas_documentos
        resultado = await rag.servico_ingestao.iniciar()
        assert resultado.status == "skipped" and resultado.motivo
        assert embeddings.chamadas_documentos == chamadas

    async def test_parametro_diferente_reingere_mesmo_sem_force(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        await ingerir(config_rag, repo, embeddings)
        outra = config_rag.model_copy(update={"rag_chunk_tokens": 300})
        rag = await montar_rag(outra, repo, embeddings)
        resultado = await rag.servico_ingestao.iniciar()
        await rag.servico_ingestao.aguardar()
        assert resultado.status == "running"

    async def test_arquivo_ausente(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
        tmp_path: object,
    ) -> None:
        config = config_rag.model_copy(update={"rag_arquivo": CONTRATO.parent / "nao-existe.md"})
        rag = await montar_rag(config, repo, embeddings)
        with pytest.raises(ArquivoAusente):
            await rag.servico_ingestao.iniciar()
        assert "criar_ingestao" not in repo.chamadas

    async def test_ingestoes_running_orfas_viram_failed_na_inicializacao(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        orfa = RegistroIngestao(uuid4(), "x", "h", "m", DIMENSOES_TESTE, 700, 100)
        await repo.criar_ingestao(orfa)
        await montar_rag(config_rag, repo, embeddings)
        assert repo.ingestoes[orfa.id].status == "failed"
        # e o índice único foi liberado: uma nova ingestão pode começar
        await repo.criar_ingestao(
            RegistroIngestao(uuid4(), "x", "h2", "m", DIMENSOES_TESTE, 700, 100)
        )

    async def test_encerrar_cancela_e_marca_como_failed(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        rag = await montar_rag(config_rag, repo, embeddings)
        embeddings.portao = threading.Event()
        await rag.servico_ingestao.iniciar()
        await asyncio.sleep(0.05)
        await rag.servico_ingestao.encerrar()
        ultima = await repo.obter_ultima()
        assert ultima is not None and (ultima.status, ultima.erro) == ("failed", "CancelledError")

    async def test_status_indica_incompatibilidade_de_modelo(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        rag = await ingerir(config_rag, repo, embeddings)
        assert (await rag.servico_ingestao.status()).compativel is True
        outra = config_rag.model_copy(update={"openai_embedding_model": "text-embedding-3-large"})
        outro = await montar_rag(outra, repo, embeddings)
        status = await outro.servico_ingestao.status()
        assert status.ativa is not None and status.compativel is False

    async def test_dimensao_divergente_da_coluna_falha_na_inicializacao(
        self,
        config_rag: Configuracoes,
        repo: RepositorioEmMemoria,
        embeddings: EmbeddingsPorPalavras,
    ) -> None:
        repo.dimensao_coluna = 1536  # coluna criada com outra dimensão
        with pytest.raises(RuntimeError, match="EMBEDDING_DIMENSOES"):
            await montar_rag(config_rag, repo, embeddings)
