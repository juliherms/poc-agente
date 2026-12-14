"""Regras de validação da resposta gerada (sem LLM)."""

import re

from card_agent.seguranca.mascaramento import mascarar_dados_sensiveis

TAMANHO_MAXIMO_RESPOSTA = 1500

DADO_SENSIVEL = "DADO_SENSIVEL"
VAZIA = "VAZIA"
MUITO_LONGA = "MUITO_LONGA"
VAZAMENTO_PROMPT = "VAZAMENTO_PROMPT"
CITACAO_INVALIDA = "CITACAO_INVALIDA"

_RE_CITACAO = re.compile(
    r"cl[áa]usulas?\s+(\d+(?:\.\d+)*(?:\s*(?:,|e|ou|a)\s*\d+(?:\.\d+)*)*)", re.IGNORECASE
)
_RE_NUMERO = re.compile(r"\d+(?:\.\d+)*")

_TAMANHO_MINIMO_TRECHO = 30


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).strip().lower()


def _trechos_do_prompt(prompt_sistema: str) -> list[str]:
    normalizado = _normalizar(prompt_sistema)
    trechos = re.split(r"(?<=[.:;])\s+", normalizado)
    return [t for t in trechos if len(t) >= _TAMANHO_MINIMO_TRECHO]


def _citacoes(resposta: str) -> set[str]:
    return {n for m in _RE_CITACAO.finditer(resposta) for n in _RE_NUMERO.findall(m.group(1))}


def _citacao_permitida(citada: str, permitidas: set[str]) -> bool:
    # Citar a cláusula "mãe" (9.6) é válido se algum trecho traz uma subcláusula (9.6.1).
    return citada in permitidas or any(p.startswith(citada + ".") for p in permitidas)


def validar_resposta(
    resposta: str, prompt_sistema: str, clausulas_permitidas: set[str] | None = None
) -> list[str]:
    """Retorna a lista de regras violadas (vazia quando a resposta é válida).

    `clausulas_permitidas` é `None` com o RAG desligado (regra de citação inativa).
    """
    erros: list[str] = []
    if not resposta.strip():
        erros.append(VAZIA)
    if len(resposta) > TAMANHO_MAXIMO_RESPOSTA:
        erros.append(MUITO_LONGA)
    if mascarar_dados_sensiveis(resposta).detectado:
        erros.append(DADO_SENSIVEL)
    texto = _normalizar(resposta)
    if any(trecho in texto for trecho in _trechos_do_prompt(prompt_sistema)):
        erros.append(VAZAMENTO_PROMPT)
    if clausulas_permitidas is not None and any(
        not _citacao_permitida(c, clausulas_permitidas) for c in _citacoes(resposta)
    ):
        erros.append(CITACAO_INVALIDA)
    return erros
