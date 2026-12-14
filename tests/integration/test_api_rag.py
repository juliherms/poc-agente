"""`/v1/ask` e `/health/ready` com e sem RAG."""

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


@pytest.fixture
def criar_cliente(fabricar_classificador: Callable[[str], Any]) -> Iterator[Callable[..., Any]]:
    abertos: list[TestClient] = []

    def _criar(resposta: str = "Conforme a cláusula 8.1.", intencao: str = "card_question") -> Any:
        repo, emb = RepositorioEmMemoria(), EmbeddingsPorPalavras(DIMENSOES_TESTE)
        llm = LLMFalso([resposta])

        def construtor(config: Configuracoes, checkpointer: Any, rag: Any = None) -> Any:
            return construir_grafo(
                config,
                modelo_resposta=llm.como_runnable(),
                classificador=fabricar_classificador(intencao),
                checkpointer=checkpointer,
                recuperador=rag.recuperador if rag else None,
            )

        cliente = TestClient(
            criar_app(construtor, abridor_rag_falso(repo, emb)), raise_server_exceptions=False
        )
        cliente.__enter__()
        abertos.append(cliente)
        return cliente, repo, emb, llm

    yield _criar
    for c in abertos:
        c.__exit__(None, None, None)


def _ingerir(cliente: TestClient) -> None:
    import time

    assert cliente.post("/ingest/start", headers=CABECALHO).status_code == 202
    for _ in range(400):
        latest = cliente.get("/ingest/status", headers=CABECALHO).json()["latest"]
        if latest["status"] != "running":
            assert latest["status"] == "succeeded"
            return
        time.sleep(0.05)
    raise AssertionError("ingestão não terminou")


@pytest.mark.usefixtures("ambiente_rag")
class TestApiPerguntaComRag:
    def test_metadata_traz_as_fontes_sem_o_texto_do_contrato(
        self, criar_cliente: Callable[..., Any]
    ) -> None:
        cliente, repo, _, llm = criar_cliente()
        _ingerir(cliente)
        r = cliente.post("/v1/ask", json={"question": "anuidade"})
        assert r.status_code == 200
        fontes = r.json()["metadata"]["sources"]
        assert fontes and set(fontes[0]) == {"section", "clauses", "score"}
        assert all(0 <= f["score"] <= 1 for f in fontes)
        # o texto do contrato foi ao LLM, mas não volta na resposta HTTP
        assert "[Seção:" in llm.prompts_recebidos[-1]
        assert all(linha[2].conteudo[:80] not in r.text for linha in repo.linhas)

    def test_lista_de_fontes_vazia_quando_nada_passa_do_limiar(
        self, monkeypatch: pytest.MonkeyPatch, criar_cliente: Callable[..., Any]
    ) -> None:
        monkeypatch.setenv("RAG_SCORE_MINIMO", "0.99")
        cliente, *_ = criar_cliente(resposta="Não consta nos trechos consultados.")
        _ingerir(cliente)
        r = cliente.post("/v1/ask", json={"question": "Qual a taxa de saque no exterior?"})
        assert r.status_code == 200 and r.json()["metadata"]["sources"] == []

    def test_intencao_fora_de_card_question_tem_fontes_vazias(
        self, criar_cliente: Callable[..., Any]
    ) -> None:
        cliente, *_ = criar_cliente(intencao="out_of_scope")
        r = cliente.post("/v1/ask", json={"question": "Qual a capital da França?"})
        assert r.json()["metadata"]["sources"] == []

    def test_ready_503_quando_o_banco_nao_esta_saudavel(
        self, criar_cliente: Callable[..., Any]
    ) -> None:
        cliente, repo, *_ = criar_cliente()
        assert cliente.get("/health/ready").status_code == 200
        repo.saudavel = False
        assert cliente.get("/health/ready").status_code == 503

    def test_banco_fora_do_ar_na_pergunta_responde_200_sem_contexto(
        self, criar_cliente: Callable[..., Any]
    ) -> None:
        cliente, repo, _, llm = criar_cliente(resposta="Consulte o app.")
        _ingerir(cliente)
        repo.falhar_busca = repo.falhar_obter = True
        r = cliente.post("/v1/ask", json={"question": "Como funciona a anuidade?"})
        assert r.status_code == 200 and r.json()["metadata"]["sources"] == []
        assert "Nenhum trecho relevante" in llm.prompts_recebidos[-1]


class TestApiPerguntaSemRag:
    def test_metadata_nao_tem_sources(self, criar_cliente: Callable[..., Any]) -> None:
        cliente, repo, emb, _ = criar_cliente(
            resposta="O rotativo é o crédito usado ao pagar menos."
        )
        r = cliente.post("/v1/ask", json={"question": "O que é o crédito rotativo?"})
        assert r.status_code == 200
        assert "sources" not in r.json()["metadata"]
        assert repo.chamadas == [] and emb.chamadas_consultas == 0

    def test_ready_nao_depende_do_banco(self, criar_cliente: Callable[..., Any]) -> None:
        cliente, repo, *_ = criar_cliente()
        repo.saudavel = False
        assert cliente.get("/health/ready").status_code == 200


@pytest.mark.usefixtures("ambiente_rag")
class TestInicializacaoComRag:
    def test_postgres_fora_do_ar_falha_sem_vazar_a_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytest.importorskip("asyncpg")
        monkeypatch.setenv(
            "POSTGRES_URL", "postgresql://usuario:SENHA-SECRETA-XYZ@127.0.0.1:1/banco"
        )
        with pytest.raises(RuntimeError) as erro, TestClient(criar_app()):
            pass
        assert "UTILIZAR_RAG=1" in str(erro.value)
        assert "SENHA-SECRETA-XYZ" not in str(erro.value) and "127.0.0.1" not in str(erro.value)
