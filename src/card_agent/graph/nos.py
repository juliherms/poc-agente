"""Nós do grafo do agente."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import Runnable

from card_agent.configuracao import Configuracoes
from card_agent.graph.estado import ClassificacaoIntencao, EstadoAgente
from card_agent.graph.validacao import validar_resposta
from card_agent.prompts import (
    TEMPLATE_ESCLARECIMENTO,
    TEMPLATE_FALLBACK,
    TEMPLATE_RECUSA,
    carregar_prompt,
)
from card_agent.rag.recuperador import formatar_contexto
from card_agent.seguranca.mascaramento import mascarar_dados_sensiveis


def _montar_prompt(texto_sistema: str) -> ChatPromptTemplate:
    return ChatPromptTemplate.from_messages(
        [
            ("system", texto_sistema),
            MessagesPlaceholder("historico"),
            ("human", "{pergunta}"),
        ]
    )


class NosAgente:
    """Conjunto de nós que compartilham configuração e modelos."""

    def __init__(
        self,
        config: Configuracoes,
        modelo_resposta: BaseChatModel,
        classificador: Runnable[object, ClassificacaoIntencao],
        recuperador: Any | None = None,
    ) -> None:
        self._config = config
        self._recuperador = recuperador  # None com UTILIZAR_RAG=0
        self._prompt_sistema = carregar_prompt("resposta_sistema")
        if recuperador is not None:
            prompt_rag = carregar_prompt("resposta_sistema_rag")
            self._cadeia_resposta = _montar_prompt(prompt_rag) | modelo_resposta
            # A validação de vazamento considera as frases dos dois prompts.
            self._prompt_sistema = f"{self._prompt_sistema}\n{prompt_rag}"
        else:
            self._cadeia_resposta = _montar_prompt(self._prompt_sistema) | modelo_resposta
        self._cadeia_classificacao = _montar_prompt(carregar_prompt("classificar")) | classificador

    def _historico(self, estado: EstadoAgente) -> list[BaseMessage]:
        """Mensagens anteriores à pergunta atual, limitadas por `max_history_messages`."""
        anteriores = list(estado.get("messages", []))[:-1]
        limite = self._config.max_history_messages
        return anteriores[-limite:] if limite > 0 else []

    async def sanitizar_entrada(self, estado: EstadoAgente) -> EstadoAgente:
        # A entrada já chega mascarada (montar_entrada); reaplicar é uma segunda barreira.
        resultado = mascarar_dados_sensiveis(estado["pergunta"])
        atualizacao: EstadoAgente = {
            "pergunta": resultado.texto,
            "dados_sensiveis_detectados": bool(estado.get("dados_sensiveis_detectados"))
            or resultado.detectado,
            "messages": [HumanMessage(content=resultado.texto)],
        }
        if self._recuperador is not None:
            # A sessão reaproveita o estado: limpa as fontes do turno anterior.
            atualizacao["trechos_ids"] = []
            atualizacao["fontes"] = []
        return atualizacao

    async def classificar_intencao(self, estado: EstadoAgente) -> EstadoAgente:
        classificacao = await self._cadeia_classificacao.ainvoke(
            {"historico": self._historico(estado), "pergunta": estado["pergunta"]}
        )
        # Saída estruturada inválida: pede esclarecimento em vez de assumir escopo.
        intencao = classificacao.intencao if classificacao is not None else "ambiguous"
        return {"intencao": intencao}

    @staticmethod
    def _pergunta_anterior(estado: EstadoAgente) -> str | None:
        """Última pergunta do usuário antes da atual (já mascarada, vinda do histórico)."""
        for mensagem in reversed(list(estado.get("messages", []))[:-1]):
            if isinstance(mensagem, HumanMessage) and isinstance(mensagem.content, str):
                return mensagem.content
        return None

    async def recuperar_contexto(self, estado: EstadoAgente) -> EstadoAgente:
        assert self._recuperador is not None
        trechos = await self._recuperador.recuperar(
            estado["pergunta"], self._pergunta_anterior(estado)
        )
        return {
            "trechos_ids": [t.id for t in trechos],
            "fontes": [
                {"secao": t.secao, "clausulas": list(t.clausulas), "score": round(t.score, 4)}
                for t in trechos
            ],
        }

    async def gerar_resposta(self, estado: EstadoAgente) -> EstadoAgente:
        entrada: dict[str, Any] = {
            "historico": self._historico(estado),
            "pergunta": estado["pergunta"],
        }
        if self._recuperador is not None:
            trechos = await self._recuperador.obter_trechos(estado.get("trechos_ids", []))
            entrada["contexto"] = formatar_contexto(trechos)
        mensagem = await self._cadeia_resposta.ainvoke(entrada)
        uso = getattr(mensagem, "usage_metadata", None) or {}
        conteudo = mensagem.content
        return {
            "resposta": conteudo if isinstance(conteudo, str) else str(conteudo),
            "tentativas": estado.get("tentativas", 0) + 1,
            "tokens_prompt": estado.get("tokens_prompt", 0) + uso.get("input_tokens", 0),
            "tokens_resposta": estado.get("tokens_resposta", 0) + uso.get("output_tokens", 0),
        }

    async def validar_resposta(self, estado: EstadoAgente) -> EstadoAgente:
        permitidas: set[str] | None = None
        if self._recuperador is not None:
            permitidas = {c for f in estado.get("fontes", []) for c in f.get("clausulas", [])}
        erros = validar_resposta(estado["resposta"], self._prompt_sistema, permitidas)
        atualizacao: EstadoAgente = {"erros_validacao": erros}
        if not erros:
            # Só respostas aprovadas entram no histórico da sessão.
            atualizacao["messages"] = [AIMessage(content=estado["resposta"])]
        return atualizacao

    async def pedir_esclarecimento(self, estado: EstadoAgente) -> EstadoAgente:
        return self._resposta_fixa(TEMPLATE_ESCLARECIMENTO)

    async def recusar(self, estado: EstadoAgente) -> EstadoAgente:
        return self._resposta_fixa(TEMPLATE_RECUSA)

    async def fallback(self, estado: EstadoAgente) -> EstadoAgente:
        return self._resposta_fixa(TEMPLATE_FALLBACK)

    @staticmethod
    def _resposta_fixa(texto: str) -> EstadoAgente:
        return {"resposta": texto, "messages": [AIMessage(content=texto)]}
