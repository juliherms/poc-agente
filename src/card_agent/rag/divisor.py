"""Divisão do contrato em trechos, respeitando seções e cláusulas numeradas."""

import re
from dataclasses import dataclass
from functools import lru_cache

from card_agent.rag.modelos import TrechoDividido

PARTE_SUMARIO = "sumario"
PARTE_CONTRATO = "contrato"
PARTE_ANEXO = "anexo"
SECAO_ANEXO = "ANEXO - BENEFÍCIOS E RECOMPENSAS"

_TAMANHO_MINIMO_SECAO = 30
_RE_CABECALHO = re.compile(r"^##\s+(.+?)\s*$")
_RE_INICIO_CONTRATO = re.compile(r"^[IVXLC]+\.\s")
_RE_CLAUSULA = re.compile(r"^- (\d+(?:\.\d+)*)\s")
_RE_PREFIXO_TABELA = re.compile(r"^TABELA .*? - ORDENADOS POR - ", re.IGNORECASE)
_RE_SEPARADOR = re.compile(r"^\|[\s:|-]+\|?$")
_RE_SENTENCAS = re.compile(r"(?<=[.;!?])\s+")


@lru_cache(maxsize=1)
def _codificador():  # type: ignore[no-untyped-def]
    try:
        import tiktoken

        return tiktoken.get_encoding("cl100k_base")
    except Exception:  # noqa: BLE001 - sem rede/cache do tiktoken, cai na estimativa
        return None


def contar_tokens(texto: str) -> int:
    """Conta tokens com `cl100k_base` (estimativa de 1 token a cada 4 caracteres se indisponível)."""
    codificador = _codificador()
    if codificador is None:
        return max(1, len(texto) // 4)
    return len(codificador.encode(texto))


@dataclass(frozen=True)
class _Unidade:
    texto: str
    tokens: int
    clausula: str | None


def normalizar(texto: str) -> str:
    """Remove BOM, converte CRLF em LF e apara espaços."""
    return texto.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").strip()


def _quebrar_por_tokens(texto: str, limite: int) -> list[str]:
    """Último recurso: corta por tokens quando não há sentença que caiba."""
    codificador = _codificador()
    if codificador is None:
        tamanho = limite * 4
        return [texto[i : i + tamanho] for i in range(0, len(texto), tamanho)]
    ids = codificador.encode(texto)
    return [codificador.decode(ids[i : i + limite]) for i in range(0, len(ids), limite)]


def _dividir_unidade_grande(unidade: _Unidade, limite: int, sobreposicao: int) -> list[_Unidade]:
    """Divide uma unidade acima do limite por sentenças, com sobreposição da última sentença."""
    sentencas: list[str] = []
    for sentenca in _RE_SENTENCAS.split(unidade.texto):
        if contar_tokens(sentenca) + 1 > limite:
            sentencas.extend(_quebrar_por_tokens(sentenca, limite - 1))
        else:
            sentencas.append(sentenca)

    pedacos: list[list[str]] = []
    atual: list[str] = []
    tokens_atuais = 0
    for sentenca in sentencas:
        tokens = contar_tokens(sentenca) + 1  # +1: separador entre sentenças
        if atual and tokens_atuais + tokens > limite:
            pedacos.append(atual)
            ultima = atual[-1]
            tokens_ultima = contar_tokens(ultima) + 1
            if tokens_ultima <= sobreposicao and tokens_ultima + tokens <= limite:
                atual, tokens_atuais = [ultima], tokens_ultima
            else:
                atual, tokens_atuais = [], 0
        atual.append(sentenca)
        tokens_atuais += tokens
    if atual:
        pedacos.append(atual)

    resultado: list[_Unidade] = []
    for pedaco in pedacos:
        texto = " ".join(pedaco)
        resultado.append(_Unidade(texto, contar_tokens(texto), unidade.clausula))
    return resultado


def _empacotar(unidades: list[_Unidade], limite: int, sobreposicao: int) -> list[list[_Unidade]]:
    """Agrupa unidades consecutivas até `limite` tokens, repetindo a última se couber."""
    expandidas: list[_Unidade] = []
    for unidade in unidades:
        if unidade.tokens + 1 > limite:
            expandidas.extend(_dividir_unidade_grande(unidade, limite, sobreposicao))
        else:
            expandidas.append(unidade)

    grupos: list[list[_Unidade]] = []
    atual: list[_Unidade] = []
    tokens_atuais = 0
    for unidade in expandidas:
        custo = unidade.tokens + 1  # +1: separador entre unidades
        if atual and tokens_atuais + custo > limite:
            grupos.append(atual)
            ultima = atual[-1]
            custo_ultima = ultima.tokens + 1
            if custo_ultima <= sobreposicao and custo_ultima + custo <= limite:
                atual, tokens_atuais = [ultima], custo_ultima
            else:
                atual, tokens_atuais = [], 0
        atual.append(unidade)
        tokens_atuais += custo
    if atual:
        grupos.append(atual)
    return grupos


def _celulas(linha: str) -> list[str]:
    partes = [c.strip() for c in linha.strip().split("|")]
    return partes[1:-1] if linha.strip().endswith("|") else partes[1:]


def _unidades_da_tabela(linhas: list[str]) -> list[_Unidade]:
    """Converte linhas de tabelas Markdown em textos "benefício - coluna: valor; ..."."""
    unidades: list[_Unidade] = []
    cabecalho: list[str] = []
    for indice, linha in enumerate(linhas):
        if _RE_SEPARADOR.match(linha):
            continue
        celulas = _celulas(linha)
        proxima_e_separador = indice + 1 < len(linhas) and bool(
            _RE_SEPARADOR.match(linhas[indice + 1])
        )
        if proxima_e_separador:
            cabecalho = [_RE_PREFIXO_TABELA.sub("", c) for c in celulas]
            continue
        if len(celulas) < 3 or not celulas[1]:
            continue
        valores = [
            f"{cabecalho[i] if i < len(cabecalho) and cabecalho[i] else f'coluna {i + 1}'}: {v}"
            for i, v in enumerate(celulas)
            if i >= 2 and v
        ]
        if not valores:
            continue
        texto = f"{celulas[1]} - " + "; ".join(valores)
        unidades.append(_Unidade(texto, contar_tokens(texto), None))
    return unidades


def _unidades_do_texto(linhas: list[str]) -> list[_Unidade]:
    unidades: list[_Unidade] = []
    for linha in linhas:
        correspondencia = _RE_CLAUSULA.match(linha)
        texto = linha[2:].strip() if linha.startswith("- ") else linha
        unidades.append(
            _Unidade(
                texto, contar_tokens(texto), correspondencia.group(1) if correspondencia else None
            )
        )
    return unidades


@dataclass
class _Secao:
    titulo: str
    parte: str
    corpo: list[str]


def _separar_secoes(texto: str) -> list[_Secao]:
    secoes: list[_Secao] = []
    parte = PARTE_SUMARIO
    atual: _Secao | None = None
    for linha in texto.split("\n"):
        cabecalho = _RE_CABECALHO.match(linha)
        if cabecalho:
            titulo = cabecalho.group(1)
            if parte == PARTE_SUMARIO and _RE_INICIO_CONTRATO.match(titulo):
                parte = PARTE_CONTRATO
            atual = _Secao(titulo, parte, [])
            secoes.append(atual)
        elif atual is not None and linha.strip():
            atual.corpo.append(linha.strip())
    return secoes


def dividir_documento(
    texto: str, *, chunk_tokens: int = 700, sobreposicao: int = 100
) -> list[TrechoDividido]:
    """Divide o documento em trechos. Determinístico para a mesma entrada."""
    trechos: list[TrechoDividido] = []
    for secao in _separar_secoes(normalizar(texto)):
        linhas_tabela = [linha for linha in secao.corpo if linha.startswith("|")]
        if linhas_tabela:
            primeira = secao.corpo.index(linhas_tabela[0])
            posteriores = [linha for linha in secao.corpo[primeira:] if not linha.startswith("|")]
            unidades = _unidades_da_tabela(linhas_tabela) + _unidades_do_texto(posteriores)
            parte, titulo = PARTE_ANEXO, SECAO_ANEXO
        else:
            if sum(len(linha) for linha in secao.corpo) < _TAMANHO_MINIMO_SECAO:
                continue
            unidades = _unidades_do_texto(secao.corpo)
            parte, titulo = secao.parte, secao.titulo

        for grupo in _empacotar(unidades, chunk_tokens, sobreposicao):
            conteudo = "\n".join(u.texto for u in grupo)
            clausulas = tuple(dict.fromkeys(u.clausula for u in grupo if u.clausula))
            trechos.append(
                TrechoDividido(
                    ordem=len(trechos),
                    parte=parte,
                    secao=titulo,
                    clausulas=clausulas,
                    conteudo=conteudo,
                    tokens=contar_tokens(conteudo),
                )
            )
    return trechos
