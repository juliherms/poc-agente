from card_agent.grafo.estado import EstadoAgente
from card_agent.grafo.roteamento import rotear_apos_validacao, rotear_por_intencao


def test_rotear_por_intencao() -> None:
    assert rotear_por_intencao({"intencao": "unsafe"}) == "unsafe"


def test_validacao_aprovada() -> None:
    estado: EstadoAgente = {"erros_validacao": [], "tentativas": 1}
    assert rotear_apos_validacao(estado, 2) == "ok"


def test_validacao_reprovada_com_tentativas_restantes() -> None:
    estado: EstadoAgente = {"erros_validacao": ["VAZIA"], "tentativas": 1}
    assert rotear_apos_validacao(estado, 2) == "tentar_novamente"


def test_validacao_reprovada_sem_tentativas_restantes() -> None:
    estado: EstadoAgente = {"erros_validacao": ["VAZIA"], "tentativas": 2}
    assert rotear_apos_validacao(estado, 2) == "fallback"
