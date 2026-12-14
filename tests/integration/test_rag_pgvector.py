"""RAG contra um PostgreSQL com pgvector real (`pytest -m rag`).

Exige `POSTGRES_URL_TESTE` (ex.: postgresql://card_agent:card_agent_local@localhost:5433/card_agent).
Cada teste usa um schema temporário `teste_<uuid>`, removido ao final: os dados reais não são tocados.
"""

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from tests.conftest import CONTRATO, DIMENSOES_TESTE
from tests.rag.dubles import EmbeddingsPorPalavras

from card_agent.configuracao import Configuracoes
from card_agent.rag.divisor import dividir_documento
from card_agent.rag.fabrica import montar_rag
from card_agent.rag.modelos import IngestaoEmAndamento, RegistroIngestao, TrechoDividido

pytestmark = pytest.mark.rag

MODELO = "text-embedding-3-small"


@pytest.fixture
async def repo() -> AsyncIterator["RepositorioPostgres"]:
    url = os.environ.get("POSTGRES_URL_TESTE")
    if not url:
        pytest.skip("defina POSTGRES_URL_TESTE para rodar os testes com pgvector")
    asyncpg = pytest.importorskip("asyncpg")
    from card_agent.rag.banco import criar_pool
    from card_agent.rag.repositorio import RepositorioPostgres

    schema = f"teste_{uuid4().hex}"
    admin = await asyncpg.connect(url)
    await admin.execute(f'CREATE SCHEMA "{schema}"')
    pool = await criar_pool(url, schema=schema)
    repositorio = RepositorioPostgres(pool)
    try:
        yield repositorio
    finally:
        await pool.close()
        await admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        await admin.close()


def _registro(**extra: object) -> RegistroIngestao:
    base: dict[str, object] = {
        "id": uuid4(),
        "arquivo": "x.md",
        "hash_sha256": "h",
        "modelo_embedding": MODELO,
        "dimensoes": DIMENSOES_TESTE,
        "chunk_tokens": 700,
        "chunk_sobreposicao": 100,
    }
    base.update(extra)
    return RegistroIngestao(**base)  # type: ignore[arg-type]


def _vetor(posicao: int) -> list[float]:
    v = [0.0] * DIMENSOES_TESTE
    v[posicao] = 1.0
    return v


def _trecho(ordem: int, texto: str = "texto") -> TrechoDividido:
    return TrechoDividido(ordem, "contrato", "I. TESTE", (f"1.{ordem}",), f"{texto} {ordem}", 5)


async def _publicar(
    repo: "RepositorioPostgres", posicoes: list[int], **extra: object
) -> RegistroIngestao:
    registro = _registro(**extra)
    await repo.criar_ingestao(registro)
    await repo.inserir_trechos(
        registro.id, [_trecho(i) for i in range(len(posicoes))], [_vetor(p) for p in posicoes]
    )
    await repo.ativar(registro.id, len(posicoes), 5 * len(posicoes))
    return registro


from card_agent.rag.repositorio import RepositorioPostgres


class TestRepositorioPgvector:
    async def test_esquema_idempotente_e_dimensao_detectada(
        self, repo: RepositorioPostgres
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        await repo.garantir_esquema(DIMENSOES_TESTE)
        assert await repo.dimensao_da_coluna() == DIMENSOES_TESTE
        assert await repo.verificar_saude() is True

    async def test_busca_por_cosseno_em_ordem_de_similaridade(
        self, repo: RepositorioPostgres
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        await _publicar(repo, [0, 1, 2])
        consulta = [0.0] * DIMENSOES_TESTE
        consulta[1], consulta[2] = 1.0, 0.5
        encontrados = await repo.buscar(consulta, 3, MODELO, DIMENSOES_TESTE)
        assert [t.clausulas[0] for t in encontrados] == ["1.1", "1.2", "1.0"]
        assert encontrados[0].score > encontrados[1].score > encontrados[2].score
        assert 0.0 <= encontrados[2].score <= encontrados[0].score <= 1.0

    async def test_limite_k_e_obter_trechos_por_id(self, repo: RepositorioPostgres) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        await _publicar(repo, [0, 1, 2])
        encontrados = await repo.buscar(_vetor(0), 2, MODELO, DIMENSOES_TESTE)
        assert len(encontrados) == 2
        lidos = await repo.obter_trechos([encontrados[1].id, encontrados[0].id])
        assert [t.id for t in lidos] == [encontrados[1].id, encontrados[0].id]
        assert lidos[0].conteudo.startswith("texto")
        assert await repo.obter_trechos([]) == []

    async def test_so_ingestao_ativa_do_mesmo_modelo_e_dimensao_e_buscada(
        self, repo: RepositorioPostgres
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        await _publicar(repo, [0, 1])
        assert await repo.buscar(_vetor(0), 5, "outro-modelo", DIMENSOES_TESTE) == []
        assert await repo.buscar(_vetor(0), 5, MODELO, DIMENSOES_TESTE + 1) == []
        assert len(await repo.buscar(_vetor(0), 5, MODELO, DIMENSOES_TESTE)) == 2

    async def test_indice_unico_impede_duas_ingestoes_running(
        self, repo: RepositorioPostgres
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        resultados = await asyncio.gather(
            repo.criar_ingestao(_registro()),
            repo.criar_ingestao(_registro()),
            return_exceptions=True,
        )
        assert sum(isinstance(r, IngestaoEmAndamento) for r in resultados) == 1
        assert sum(r is None for r in resultados) == 1

    async def test_troca_atomica_remove_a_versao_antiga_e_mantem_uma_ativa(
        self, repo: RepositorioPostgres
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        antiga = await _publicar(repo, [0, 1])
        nova = await _publicar(repo, [2, 3, 4])
        ativa = await repo.obter_ativa()
        assert ativa is not None and ativa.id == nova.id and ativa.total_chunks == 3
        async with repo._pool.acquire() as conexao:
            por_ingestao = await conexao.fetch(
                "SELECT ingestao_id, count(*) AS n FROM chunks_contrato GROUP BY 1"
            )
            ativas = await conexao.fetchval("SELECT count(*) FROM ingestoes WHERE ativa")
        assert {(r["ingestao_id"], r["n"]) for r in por_ingestao} == {(nova.id, 3)}
        assert ativas == 1 and antiga.id != nova.id

    async def test_falhar_remove_parciais_e_preserva_a_ativa(
        self, repo: RepositorioPostgres
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        boa = await _publicar(repo, [0, 1])
        parcial = _registro()
        await repo.criar_ingestao(parcial)
        await repo.inserir_trechos(parcial.id, [_trecho(0)], [_vetor(9)])
        await repo.falhar(parcial.id, "RuntimeError")
        ultima = await repo.obter_ultima()
        assert ultima is not None and (ultima.status, ultima.erro) == ("failed", "RuntimeError")
        ativa = await repo.obter_ativa()
        assert ativa is not None and ativa.id == boa.id
        assert len(await repo.buscar(_vetor(0), 10, MODELO, DIMENSOES_TESTE)) == 2

    async def test_orfas_running_viram_failed(self, repo: RepositorioPostgres) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        await repo.criar_ingestao(_registro())
        assert await repo.marcar_orfas_como_falhas() == 1
        await repo.criar_ingestao(_registro())  # o índice único foi liberado

    async def test_dimensao_divergente_e_detectada_na_inicializacao(
        self, repo: RepositorioPostgres, config_rag: Configuracoes
    ) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        config = config_rag.model_copy(update={"embedding_dimensoes": 128})
        with pytest.raises(RuntimeError, match="EMBEDDING_DIMENSOES"):
            await montar_rag(config, repo, EmbeddingsPorPalavras(128))

    async def test_on_delete_cascade_remove_os_trechos(self, repo: RepositorioPostgres) -> None:
        await repo.garantir_esquema(DIMENSOES_TESTE)
        registro = await _publicar(repo, [0, 1])
        async with repo._pool.acquire() as conexao:
            await conexao.execute("DELETE FROM ingestoes WHERE id = $1", registro.id)
            assert await conexao.fetchval("SELECT count(*) FROM chunks_contrato") == 0


class TestIngestaoDocumentoReal:
    async def test_ingere_o_contrato_e_a_busca_encontra_a_anuidade(
        self, repo: RepositorioPostgres, config_rag: Configuracoes
    ) -> None:
        embeddings = EmbeddingsPorPalavras(DIMENSOES_TESTE)
        rag = await montar_rag(config_rag, repo, embeddings)
        esperado = len(dividir_documento(CONTRATO.read_text(encoding="utf-8")))

        await rag.servico_ingestao.iniciar()
        await rag.servico_ingestao.aguardar()
        status = await rag.servico_ingestao.status()
        assert status.ativa is not None and status.ativa.total_chunks == esperado
        assert status.ultima is not None and status.ultima.status == "succeeded"

        trechos = await rag.recuperador.recuperar("anuidade")
        assert any(t.secao.startswith("VIII.") for t in trechos)
        assert any("8.1" in t.clausulas for t in trechos)

    async def test_reingestao_identica_e_skipped_e_force_nao_duplica(
        self, repo: RepositorioPostgres, config_rag: Configuracoes
    ) -> None:
        embeddings = EmbeddingsPorPalavras(DIMENSOES_TESTE)
        rag = await montar_rag(config_rag, repo, embeddings)
        await rag.servico_ingestao.iniciar()
        await rag.servico_ingestao.aguardar()
        chamadas = embeddings.chamadas_documentos

        assert (await rag.servico_ingestao.iniciar()).status == "skipped"
        assert embeddings.chamadas_documentos == chamadas

        await rag.servico_ingestao.iniciar(forcar=True)
        await rag.servico_ingestao.aguardar()
        async with repo._pool.acquire() as conexao:
            total = await conexao.fetchval("SELECT count(*) FROM chunks_contrato")
        ativa = await repo.obter_ativa()
        assert ativa is not None and total == ativa.total_chunks

    @pytest.mark.skipif(sys.platform != "win32", reason="específico do Windows")
    async def test_funciona_no_event_loop_padrao_do_windows(
        self, repo: RepositorioPostgres
    ) -> None:
        assert "Proactor" in type(asyncio.get_running_loop()).__name__
        await repo.garantir_esquema(DIMENSOES_TESTE)
        assert await repo.verificar_saude() is True
