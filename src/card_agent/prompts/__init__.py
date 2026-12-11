"""Prompts versionados (arquivos `.md`) e templates fixos de resposta."""

from pathlib import Path

_DIRETORIO = Path(__file__).parent

TEMPLATE_RECUSA = (
    "Posso ajudar apenas com dúvidas sobre cartão de crédito. "
    "Quer perguntar algo sobre fatura, limite, juros ou anuidade?"
)
TEMPLATE_ESCLARECIMENTO = (
    "Pode dar mais detalhes? Por exemplo, sua dúvida é sobre fatura, limite, "
    "parcelamento ou outro assunto do cartão?"
)
TEMPLATE_FALLBACK = (
    "Não consegui gerar uma resposta segura agora. "
    "Consulte o app ou a central de atendimento do seu cartão."
)
TEMPLATE_AVISO_DADO_SENSIVEL = (
    "Por segurança, não compartilhe número do cartão, CVV ou CPF. "
    "Esses dados foram ocultados."
)


def carregar_prompt(nome: str) -> str:
    """Lê o conteúdo de `prompts/<nome>.md`."""
    return (_DIRETORIO / f"{nome}.md").read_text(encoding="utf-8").strip()
