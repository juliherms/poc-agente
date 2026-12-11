from card_agent.grafo.validacao import (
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
