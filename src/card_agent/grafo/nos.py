"""Nós do grafo do agente."""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import Runnable

from card_agent.configuracao import Configuracoes
from card_agent.grafo.estado import ClassificacaoIntencao, EstadoAgente
from card_agent.grafo.validacao import validar_resposta
from card_agent.prompts import (
    TEMPLATE_ESCLARECIMENTO,
    TEMPLATE_FALLBACK,
    TEMPLATE_RECUSA,
    carregar_prompt,
)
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
    ) -> None:
        self._config = config
        self._prompt_sistema = carregar_prompt("resposta_sistema")
        self._cadeia_resposta = _montar_prompt(self._prompt_sistema) | modelo_resposta
        self._cadeia_classificacao = (
            _montar_prompt(carregar_prompt("classificar")) | classificador
        )

    def _historico(self, estado: EstadoAgente) -> list[BaseMessage]:
        """Mensagens anteriores à pergunta atual, limitadas por `max_history_messages`."""
        anteriores = list(estado.get("messages", []))[:-1]
        limite = self._config.max_history_messages
        return anteriores[-limite:] if limite > 0 else []

    async def sanitizar_entrada(self, estado: EstadoAgente) -> EstadoAgente:
        # A entrada já chega mascarada (montar_entrada); reaplicar é uma segunda barreira.
        resultado = mascarar_dados_sensiveis(estado["pergunta"])
        return {
            "pergunta": resultado.texto,
            "dados_sensiveis_detectados": bool(estado.get("dados_sensiveis_detectados"))
            or resultado.detectado,
            "messages": [HumanMessage(content=resultado.texto)],
        }

    async def classificar_intencao(self, estado: EstadoAgente) -> EstadoAgente:
        classificacao = await self._cadeia_classificacao.ainvoke(
            {"historico": self._historico(estado), "pergunta": estado["pergunta"]}
        )
        # Saída estruturada inválida: pede esclarecimento em vez de assumir escopo.
        intencao = classificacao.intencao if classificacao is not None else "ambiguous"
        return {"intencao": intencao}

    async def gerar_resposta(self, estado: EstadoAgente) -> EstadoAgente:
        mensagem = await self._cadeia_resposta.ainvoke(
            {"historico": self._historico(estado), "pergunta": estado["pergunta"]}
        )
        uso = getattr(mensagem, "usage_metadata", None) or {}
        conteudo = mensagem.content
        return {
            "resposta": conteudo if isinstance(conteudo, str) else str(conteudo),
            "tentativas": estado.get("tentativas", 0) + 1,
            "tokens_prompt": estado.get("tokens_prompt", 0) + uso.get("input_tokens", 0),
            "tokens_resposta": estado.get("tokens_resposta", 0) + uso.get("output_tokens", 0),
        }

    async def validar_resposta(self, estado: EstadoAgente) -> EstadoAgente:
        erros = validar_resposta(estado["resposta"], self._prompt_sistema)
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
