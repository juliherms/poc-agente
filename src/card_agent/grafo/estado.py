"""Estado do grafo e modelo de saída estruturada da classificação."""

from typing import Annotated, Literal, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

# Valores fazem parte do contrato da API.
Intencao = Literal["card_question", "ambiguous", "out_of_scope", "unsafe"]


class EstadoAgente(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    pergunta: str  # sempre já mascarada (ver grafo/entrada.py)
    dados_sensiveis_detectados: bool
    intencao: Intencao
    resposta: str
    erros_validacao: list[str]
    tentativas: int
    tokens_prompt: int
    tokens_resposta: int


class ClassificacaoIntencao(BaseModel):
    """Saída estruturada do classificador."""

    intencao: Intencao = Field(description="Categoria da pergunta")
    motivo: str = Field(description="Justificativa curta")
