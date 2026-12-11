"""Detecção e mascaramento de dados sensíveis (PAN, CVV, CPF e validade)."""

import re
from dataclasses import dataclass

# 13 a 19 dígitos, com ou sem espaços/hífens entre eles.
_RE_PAN = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_RE_CPF = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)")
_RE_CVV = re.compile(
    r"\b(?:cvv|cvc|c[óo]digo de seguran[çc]a)\b[^\d\n]{0,15}(\d{3,4})(?!\d)",
    re.IGNORECASE,
)
_RE_VALIDADE = re.compile(
    r"\b(?:validade|vencimento do cart[ãa]o)\b[^\d\n]{0,15}(\d{2}/\d{2}(?:\d{2})?)(?!\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ResultadoMascara:
    """Resultado do mascaramento: texto seguro, se houve detecção e quais tipos."""

    texto: str
    detectado: bool
    tipos: frozenset[str]  # {"pan", "cvv", "cpf", "validade"}


def _luhn_valido(digitos: str) -> bool:
    total = 0
    for posicao, caractere in enumerate(reversed(digitos)):
        valor = int(caractere)
        if posicao % 2 == 1:
            valor *= 2
            if valor > 9:
                valor -= 9
        total += valor
    return total % 10 == 0


def _cpf_valido(digitos: str) -> bool:
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return False
    for tamanho in (9, 10):
        soma = sum(int(digitos[i]) * (tamanho + 1 - i) for i in range(tamanho))
        digito = (soma * 10 % 11) % 10
        if digito != int(digitos[tamanho]):
            return False
    return True


def _so_digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)


def _substituir_grupo(correspondencia: re.Match[str], substituto: str) -> str:
    """Troca apenas o grupo 1 da correspondência, preservando o texto ao redor."""
    inicio = correspondencia.start(1) - correspondencia.start(0)
    fim = correspondencia.end(1) - correspondencia.start(0)
    completo = correspondencia.group(0)
    return completo[:inicio] + substituto + completo[fim:]


def mascarar_dados_sensiveis(texto: str) -> ResultadoMascara:
    """Mascara PAN, CPF, CVV e validade do cartão presentes no texto."""
    tipos: set[str] = set()

    def _pan(m: re.Match[str]) -> str:
        digitos = _so_digitos(m.group(0))
        if 13 <= len(digitos) <= 19 and _luhn_valido(digitos):
            tipos.add("pan")
            return f"**** **** **** {digitos[-4:]}"
        return m.group(0)

    def _cpf(m: re.Match[str]) -> str:
        if _cpf_valido(_so_digitos(m.group(0))):
            tipos.add("cpf")
            return "***.***.***-**"
        return m.group(0)

    def _cvv(m: re.Match[str]) -> str:
        tipos.add("cvv")
        return _substituir_grupo(m, "***")

    def _validade(m: re.Match[str]) -> str:
        tipos.add("validade")
        return _substituir_grupo(m, "**/**")

    resultado = _RE_PAN.sub(_pan, texto)
    resultado = _RE_CPF.sub(_cpf, resultado)
    resultado = _RE_CVV.sub(_cvv, resultado)
    resultado = _RE_VALIDADE.sub(_validade, resultado)
    return ResultadoMascara(texto=resultado, detectado=bool(tipos), tipos=frozenset(tipos))
