"""Rotas `/ingest/*` (repositório e embeddings falsos; sem Postgres e sem OpenAI)."""

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.conftest import CHAVE_INGESTAO, DIMENSOES_TESTE, LLMFalso
from tests.rag.dubles import EmbeddingsPorPalavras, RepositorioEmMemoria, abridor_rag_falso

from card_agent.configuracao import Configuracoes
from card_agent.graph.construtor import construir_grafo
from card_agent.main import criar_app

CABECALHO = {"X-API-Key": CHAVE_INGESTAO}


class Ambiente:
    def __init__(self, cliente: TestClient, repo: RepositorioEmMemoria, emb: EmbeddingsPorPalavras):
        self.cliente, self.repo, self.embeddings = cliente, repo, emb

    def aguardar_ingestao(self, timeout: float = 20) -> dict[str, Any]:
        limite = time.time() + timeout
        while time.time() < limite:
            latest = self.cliente.get("/ingest/status", headers=CABECALHO).json()["latest"]
            if latest and latest["status"] != "running":
                return latest  # type: ignore[no-any-return]
            time.sleep(0.05)
        raise AssertionError("a ingestão não terminou a tempo")


@pytest.fixture
def criar_ambiente(
    fabricar_classificador: Callable[[str], Any],
) -> Iterator[Callable[[], Ambiente]]:
    abertos: list[TestClient] = []

    def _criar() -> Ambiente:
        repo, emb = RepositorioEmMemoria(), EmbeddingsPorPalavras(DIMENSOES_TESTE)
        llm = LLMFalso(["Resposta."])

        def construtor(config: Configuracoes, checkpointer: Any, rag: Any = None) -> Any:
            return construir_grafo(
                config,
                modelo_resposta=llm.como_runnable(),
                classificador=fabricar_classificador("card_question"),
                checkpointer=checkpointer,
                recuperador=rag.recuperador if rag else None,
            )

        cliente = TestClient(
            criar_app(construtor, abridor_rag_falso(repo, emb)), raise_server_exceptions=False
        )
        cliente.__enter__()
        abertos.append(cliente)
        return Ambiente(cliente, repo, emb)

    yield _criar
    for c in abertos:
        c.__exit__(None, None, None)


@pytest.mark.usefixtures("ambiente_rag")
class TestRotaIngestaoStart:
    def test_retorna_202_com_job_id_e_termina_com_sucesso(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        amb = criar_ambiente()
        r = amb.cliente.post("/ingest/start", headers=CABECALHO)
        assert r.status_code == 202
        corpo = r.json()
        assert (
            corpo["status"] == "running" and corpo["job_id"] and corpo["started_at"].endswith("Z")
        )
        assert corpo["file"].endswith("ContratoCartoes.md")

        latest = amb.aguardar_ingestao()
        assert latest["status"] == "succeeded" and latest["chunks"] > 0
        ativa = amb.cliente.get("/ingest/status", headers=CABECALHO).json()["active"]
        assert ativa["embedding_model"] == "text-embedding-3-small"
        assert ativa["dimensions"] == DIMENSOES_TESTE and ativa["compatible"] is True

    def test_sem_chave_401_e_chave_errada_401(self, criar_ambiente: Callable[[], Ambiente]) -> None:
        amb = criar_ambiente()
        assert amb.cliente.post("/ingest/start").status_code == 401
        r = amb.cliente.post("/ingest/start", headers={"X-API-Key": "chave-errada-qualquer"})
        assert r.status_code == 401
        assert r.headers["content-type"].startswith("application/problem+json")
        assert amb.embeddings.chamadas_documentos == 0

    def test_chave_nao_configurada_retorna_403(
        self, monkeypatch: pytest.MonkeyPatch, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        monkeypatch.setenv("INGEST_API_KEY", "")
        r = criar_ambiente().cliente.post("/ingest/start", headers=CABECALHO)
        assert r.status_code == 403
        assert r.json()["type"].endswith("/ingest-disabled")

    def test_rag_desligado_retorna_409_sem_tocar_no_repositorio(
        self, monkeypatch: pytest.MonkeyPatch, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        monkeypatch.setenv("UTILIZAR_RAG", "0")
        amb = criar_ambiente()
        r = amb.cliente.post("/ingest/start", headers=CABECALHO)
        assert r.status_code == 409 and r.json()["type"].endswith("/rag-disabled")
        assert amb.repo.chamadas == [] and amb.embeddings.chamadas_documentos == 0
        assert amb.cliente.get("/ingest/status", headers=CABECALHO).status_code == 409

    def test_disparo_durante_a_execucao_retorna_409(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        amb = criar_ambiente()
        amb.embeddings.portao = threading.Event()
        assert amb.cliente.post("/ingest/start", headers=CABECALHO).status_code == 202
        r = amb.cliente.post("/ingest/start?force=true", headers=CABECALHO)
        assert r.status_code == 409 and r.json()["type"].endswith("/ingest-in-progress")
        amb.embeddings.portao.set()
        assert amb.aguardar_ingestao()["status"] == "succeeded"

    def test_mesmo_hash_retorna_200_skipped_sem_embeddings(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        amb = criar_ambiente()
        amb.cliente.post("/ingest/start", headers=CABECALHO)
        amb.aguardar_ingestao()
        chamadas = amb.embeddings.chamadas_documentos
        r = amb.cliente.post("/ingest/start", headers=CABECALHO)
        assert r.status_code == 200
        assert r.json()["status"] == "skipped" and "force=true" in r.json()["reason"]
        assert amb.embeddings.chamadas_documentos == chamadas

    def test_force_reingere_sem_duplicar_trechos(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        amb = criar_ambiente()
        amb.cliente.post("/ingest/start", headers=CABECALHO)
        amb.aguardar_ingestao()
        total = len(amb.repo.linhas)
        chamadas = amb.embeddings.chamadas_documentos
        r = amb.cliente.post("/ingest/start?force=true", headers=CABECALHO)
        assert r.status_code == 202
        time.sleep(0.2)
        amb.aguardar_ingestao()
        assert amb.embeddings.chamadas_documentos > chamadas
        assert len(amb.repo.linhas) == total

    def test_arquivo_ausente_retorna_500_sem_vazar_o_caminho(
        self, monkeypatch: pytest.MonkeyPatch, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        monkeypatch.setenv("RAG_ARQUIVO", "/caminho/secreto/inexistente.md")
        r = criar_ambiente().cliente.post("/ingest/start", headers=CABECALHO)
        assert r.status_code == 500 and r.json()["type"].endswith("/ingest-source-missing")
        assert "secreto" not in r.text and "inexistente" not in r.text

    def test_postgres_fora_do_ar_retorna_503(self, criar_ambiente: Callable[[], Ambiente]) -> None:
        amb = criar_ambiente()
        amb.repo.falhar_conexao = True
        r = amb.cliente.post("/ingest/start", headers=CABECALHO)
        assert r.status_code == 503 and r.json()["type"].endswith("/rag-unavailable")

    def test_problem_details_nao_expoe_a_chave(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        r = criar_ambiente().cliente.post(
            "/ingest/start", headers={"X-API-Key": "outra-chave-errada"}
        )
        assert CHAVE_INGESTAO not in r.text and "outra-chave-errada" not in r.text


@pytest.mark.usefixtures("ambiente_rag")
class TestRotaIngestaoStatus:
    def test_status_vazio_antes_da_primeira_ingestao(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        r = criar_ambiente().cliente.get("/ingest/status", headers=CABECALHO)
        assert r.status_code == 200 and r.json() == {"latest": None, "active": None}

    def test_status_exige_chave(self, criar_ambiente: Callable[[], Ambiente]) -> None:
        assert criar_ambiente().cliente.get("/ingest/status").status_code == 401

    def test_ingestao_com_falha_expoe_so_o_tipo_do_erro(
        self, criar_ambiente: Callable[[], Ambiente]
    ) -> None:
        amb = criar_ambiente()
        amb.embeddings.falhar_no_lote = 1
        amb.embeddings.erro = RuntimeError("sk-segredo-na-mensagem")
        amb.cliente.post("/ingest/start", headers=CABECALHO)
        latest = amb.aguardar_ingestao()
        assert latest["status"] == "failed" and latest["error"] == "RuntimeError"
        assert "sk-segredo" not in str(latest)
