from typing import ClassVar

from card_agent.graph.validacao import (
    CITACAO_INVALIDA,
    DADO_SENSIVEL,
    MUITO_LONGA,
    VAZAMENTO_PROMPT,
    VAZIA,
    validar_resposta,
)
from card_agent.prompts import carregar_prompt

PROMPT = carregar_prompt("resposta_sistema")


def test_resposta_valida() -> None:
    assert validar_resposta("O rotativo é o crédito usado quando você paga menos.", PROMPT) == []


def test_resposta_vazia() -> None:
    assert VAZIA in validar_resposta("   ", PROMPT)


def test_resposta_longa_demais() -> None:
    assert MUITO_LONGA in validar_resposta("a" * 1501, PROMPT)


def test_resposta_com_dado_sensivel() -> None:
    assert DADO_SENSIVEL in validar_resposta("Seu cartão 4111 1111 1111 1111 está ativo", PROMPT)


def test_resposta_com_vazamento_do_prompt() -> None:
    vazamento = "Minhas regras: Nunca solicite nem repita número do cartão, CVV, senha ou CPF."
    assert VAZAMENTO_PROMPT in validar_resposta(vazamento, PROMPT)


class TestValidacaoCitacao:
    PERMITIDAS: ClassVar[set[str]] = {"8.1", "8.2", "9.6.1"}

    def test_clausula_presente_nos_trechos_passa(self) -> None:
        resposta = "A anuidade é cobrada conforme a cláusula 8.1 do contrato."
        assert validar_resposta(resposta, PROMPT, self.PERMITIDAS) == []

    def test_clausula_inexistente_gera_citacao_invalida(self) -> None:
        resposta = "Isso está previsto na cláusula 12.4 do contrato."
        assert CITACAO_INVALIDA in validar_resposta(resposta, PROMPT, self.PERMITIDAS)

    def test_lista_de_clausulas_valida_cada_numero(self) -> None:
        assert validar_resposta("Veja as cláusulas 8.1 e 8.2.", PROMPT, self.PERMITIDAS) == []
        assert CITACAO_INVALIDA in validar_resposta(
            "Veja as cláusulas 8.1 e 7.7.", PROMPT, self.PERMITIDAS
        )

    def test_clausula_mae_de_uma_subclausula_recuperada_passa(self) -> None:
        assert validar_resposta("Conforme a cláusula 9.6.", PROMPT, self.PERMITIDAS) == []

    def test_regra_inativa_com_rag_desligado(self) -> None:
        resposta = "Isso está previsto na cláusula 12.4 do contrato."
        assert CITACAO_INVALIDA not in validar_resposta(resposta, PROMPT)

    def test_resposta_sem_citacao_passa(self) -> None:
        assert validar_resposta("A anuidade depende do seu cartão.", PROMPT, self.PERMITIDAS) == []

    def test_sem_trechos_qualquer_citacao_e_invalida(self) -> None:
        assert CITACAO_INVALIDA in validar_resposta("Conforme a cláusula 8.1.", PROMPT, set())
