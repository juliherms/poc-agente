from card_agent.seguranca.mascaramento import mascarar_dados_sensiveis


def test_mascara_pan_valido_mantendo_ultimos_quatro_digitos() -> None:
    r = mascarar_dados_sensiveis("Meu cartão 4111 1111 1111 1111 foi recusado")
    assert r.detectado and "pan" in r.tipos
    assert "**** **** **** 1111" in r.texto
    assert "4111 1111 1111 1111" not in r.texto


def test_mascara_pan_com_hifens_e_sem_separador() -> None:
    assert "4111111111111111" not in mascarar_dados_sensiveis("4111111111111111").texto
    assert "4111-1111" not in mascarar_dados_sensiveis("4111-1111-1111-1111").texto


def test_nao_mascara_sequencia_que_falha_no_luhn() -> None:
    r = mascarar_dados_sensiveis("Protocolo 1234 5678 9012 3456")
    assert not r.detectado
    assert r.texto == "Protocolo 1234 5678 9012 3456"


def test_mascara_cpf_valido_com_e_sem_pontuacao() -> None:
    assert mascarar_dados_sensiveis("CPF 529.982.247-25").texto == "CPF ***.***.***-**"
    assert mascarar_dados_sensiveis("CPF 52998224725").texto == "CPF ***.***.***-**"


def test_nao_mascara_cpf_com_digitos_verificadores_invalidos() -> None:
    assert not mascarar_dados_sensiveis("CPF 529.982.247-26").detectado
    assert not mascarar_dados_sensiveis("111.111.111-11").detectado


def test_mascara_cvv_contextual() -> None:
    r = mascarar_dados_sensiveis("o CVV é 123 e o código de segurança: 4567")
    assert "123" not in r.texto and "4567" not in r.texto
    assert "cvv" in r.tipos


def test_nao_mascara_numero_solto_sem_contexto_de_cvv() -> None:
    assert not mascarar_dados_sensiveis("Tenho 123 dúvidas").detectado


def test_mascara_validade() -> None:
    r = mascarar_dados_sensiveis("validade 12/2030")
    assert r.texto == "validade **/**"
    assert "validade" in r.tipos


def test_texto_ja_mascarado_nao_e_detectado_novamente() -> None:
    primeiro = mascarar_dados_sensiveis("cartão 4111 1111 1111 1111")
    assert not mascarar_dados_sensiveis(primeiro.texto).detectado


def test_texto_sem_dados_sensiveis() -> None:
    r = mascarar_dados_sensiveis("O que é o crédito rotativo?")
    assert not r.detectado and r.tipos == frozenset()
