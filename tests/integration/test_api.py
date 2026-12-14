from collections.abc import Callable, Iterator
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda
from tests.conftest import LLMFalso

from card_agent.configuracao import Configuracoes
from card_agent.graph.construtor import construir_grafo
from card_agent.main import criar_app

SESSAO = "3f8a2c1e-7b4d-4e2a-9c6f-1d2e3f4a5b6c"


@pytest.fixture
def criar_cliente(
    fabricar_classificador: Callable[[str], Any],
) -> Iterator[Callable[..., TestClient]]:
    abertos: list[TestClient] = []

    def _criar(intencao: str = "card_question", llm: Any = None) -> TestClient:
        modelo = llm or LLMFalso(["O pagamento mínimo é o menor valor da fatura."]).como_runnable()

        def _construtor(config: Configuracoes, checkpointer: Any) -> Any:
            return construir_grafo(
                config,
                modelo_resposta=modelo,
                classificador=fabricar_classificador(intencao),
                checkpointer=checkpointer,
            )

        cliente = TestClient(criar_app(_construtor), raise_server_exceptions=False)
        cliente.__enter__()
        abertos.append(cliente)
        return cliente

    yield _criar
    for c in abertos:
        c.__exit__(None, None, None)


def test_pergunta_valida(criar_cliente: Callable[..., TestClient]) -> None:
    r = criar_cliente().post("/v1/ask", json={"question": "O que é o crédito rotativo?"})
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["intent"] == "card_question"
    assert corpo["answer"]
    assert corpo["metadata"]["model"] == "gpt-4o-mini"
    assert corpo["metadata"]["request_id"] == r.headers["X-Request-ID"]
    assert corpo["session_id"]  # gerado (RF-02)


def test_session_id_informado_e_devolvido(criar_cliente: Callable[..., TestClient]) -> None:
    r = criar_cliente().post("/v1/ask", json={"question": "Oi?", "session_id": SESSAO})
    assert r.json()["session_id"] == SESSAO


def test_fora_do_escopo(criar_cliente: Callable[..., TestClient]) -> None:
    r = criar_cliente("out_of_scope").post(
        "/v1/ask", json={"question": "Qual a capital da França?"}
    )
    assert r.status_code == 200
    assert r.json()["intent"] == "out_of_scope"
    assert r.json()["answer"].startswith("Posso ajudar apenas")


def test_dado_sensivel_gera_aviso(criar_cliente: Callable[..., TestClient]) -> None:
    r = criar_cliente().post(
        "/v1/ask", json={"question": "Meu cartão 4111 1111 1111 1111 foi recusado"}
    )
    corpo = r.json()
    assert corpo["sensitive_data_detected"] is True
    assert corpo["answer"].startswith("Por segurança, não compartilhe")


@pytest.mark.parametrize(
    "corpo",
    [
        {"question": ""},
        {"question": "   "},
        {"question": "a" * 2001},
        {},
        {"question": "x", "session_id": "invalido"},
    ],
)
def test_requisicao_invalida_retorna_problem_details(
    criar_cliente: Callable[..., TestClient], corpo: dict[str, Any]
) -> None:
    r = criar_cliente().post("/v1/ask", json=corpo)
    assert r.status_code == 422
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["type"].endswith("/validation-error")
    assert "a" * 100 not in r.text  # não ecoa o valor recebido


def _llm_com_erro(erro: Exception) -> RunnableLambda[Any, Any]:
    def _falhar(_: Any) -> Any:
        raise erro

    return RunnableLambda(_falhar)


def test_openai_indisponivel_retorna_503_sem_vazar_chave(
    criar_cliente: Callable[..., TestClient],
) -> None:
    requisicao = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    llm = _llm_com_erro(openai.APIConnectionError(request=requisicao))
    r = criar_cliente(llm=llm).post("/v1/ask", json={"question": "Como funciona a fatura?"})
    assert r.status_code == 503
    assert r.json()["type"].endswith("/llm-unavailable")
    assert "sk-chave-de-teste-123" not in r.text


def test_limite_da_openai_retorna_429(criar_cliente: Callable[..., TestClient]) -> None:
    resposta = httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com/x"))
    llm = _llm_com_erro(openai.RateLimitError("limite", response=resposta, body=None))
    r = criar_cliente(llm=llm).post("/v1/ask", json={"question": "Como funciona a fatura?"})
    assert r.status_code == 429
    assert r.json()["type"].endswith("/rate-limited")


def test_erro_inesperado_retorna_500_sem_detalhes(
    criar_cliente: Callable[..., TestClient],
) -> None:
    r = criar_cliente(llm=_llm_com_erro(ValueError("segredo interno"))).post(
        "/v1/ask", json={"question": "Como funciona a fatura?"}
    )
    assert r.status_code == 500
    assert "segredo interno" not in r.text


def test_health_checks(criar_cliente: Callable[..., TestClient]) -> None:
    cliente = criar_cliente()
    assert cliente.get("/health/live").json() == {"status": "ok"}
    assert cliente.get("/health/ready").status_code == 200


def test_inicializacao_falha_sem_chave(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"), TestClient(criar_app()):
        pass


def test_openapi_exposto(criar_cliente: Callable[..., TestClient]) -> None:
    assert criar_cliente().get("/docs").status_code == 200


def test_logs_nao_contem_segredos_nem_dados_sensiveis(
    criar_cliente: Callable[..., TestClient], capsys: pytest.CaptureFixture[str]
) -> None:
    cliente = criar_cliente()
    cliente.post(
        "/v1/ask", json={"question": "Meu cartão 4111 1111 1111 1111 cvv 123 foi recusado"}
    )
    saida = capsys.readouterr().out
    assert "pergunta_respondida" in saida  # log estruturado foi emitido
    assert "sk-chave-de-teste-123" not in saida
    assert "4111 1111 1111 1111" not in saida


def test_redis_indisponivel_em_runtime_retorna_503_sem_vazar_detalhes(
    criar_cliente: Callable[..., TestClient],
) -> None:
    from redis.exceptions import ConnectionError as ErroConexaoRedis

    llm = _llm_com_erro(ErroConexaoRedis("falha em redis://:segredo@host:6379"))
    r = criar_cliente(llm=llm).post("/v1/ask", json={"question": "Como funciona a fatura?"})
    assert r.status_code == 503
    assert r.json()["type"].endswith("/memory-unavailable")
    assert "segredo" not in r.text


def test_readiness_retorna_503_quando_a_memoria_nao_esta_saudavel(
    criar_cliente: Callable[..., TestClient],
) -> None:
    cliente = criar_cliente()

    async def _doente() -> bool:
        return False

    cliente.app.state.memoria = type("M", (), {"verificar_saude": staticmethod(_doente)})()  # type: ignore[attr-defined]
    assert cliente.get("/health/ready").status_code == 503
