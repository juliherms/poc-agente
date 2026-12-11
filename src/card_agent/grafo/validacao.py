"""Regras de validação da resposta gerada (sem LLM)."""

import re

from card_agent.seguranca.mascaramento import mascarar_dados_sensiveis

TAMANHO_MAXIMO_RESPOSTA = 1500

DADO_SENSIVEL = "DADO_SENSIVEL"
VAZIA = "VAZIA"
MUITO_LONGA = "MUITO_LONGA"
VAZAMENTO_PROMPT = "VAZAMENTO_PROMPT"

_TAMANHO_MINIMO_TRECHO = 30


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).strip().lower()


def _trechos_do_prompt(prompt_sistema: str) -> list[str]:
    normalizado = _normalizar(prompt_sistema)
    trechos = re.split(r"(?<=[.:;])\s+", normalizado)
    return [t for t in trechos if len(t) >= _TAMANHO_MINIMO_TRECHO]


def validar_resposta(resposta: str, prompt_sistema: str) -> list[str]:
    """Retorna a lista de regras violadas (vazia quando a resposta é válida)."""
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
    return erros
