"""Montagem da entrada do grafo.

O mascaramento acontece **antes** de invocar o grafo: o texto original nunca entra no
estado e, portanto, nunca chega ao checkpointer (memória do processo ou Redis).
"""

from card_agent.grafo.estado import EstadoAgente
from card_agent.seguranca.mascaramento import mascarar_dados_sensiveis


def montar_entrada(pergunta: str) -> EstadoAgente:
    resultado = mascarar_dados_sensiveis(pergunta)
    return {
        "pergunta": resultado.texto,
        "dados_sensiveis_detectados": resultado.detectado,
        "tentativas": 0,
        "erros_validacao": [],
        "tokens_prompt": 0,
        "tokens_resposta": 0,
    }
