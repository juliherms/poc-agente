from card_agent.graph.entrada import montar_entrada


def test_entrada_do_grafo_nunca_contem_o_texto_original() -> None:
    entrada = montar_entrada("Meu cartão 4111 1111 1111 1111 foi recusado, cpf 529.982.247-25")
    assert entrada["dados_sensiveis_detectados"] is True
    assert "4111 1111 1111 1111" not in str(entrada)
    assert "529.982.247-25" not in str(entrada)
    assert "**** **** **** 1111" in entrada["pergunta"]


def test_entrada_sem_dado_sensivel() -> None:
    entrada = montar_entrada("O que é o rotativo?")
    assert entrada["dados_sensiveis_detectados"] is False
    assert entrada["pergunta"] == "O que é o rotativo?"
