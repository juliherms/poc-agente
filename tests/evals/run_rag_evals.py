"""Eval de recuperação do RAG (usa a OpenAI real e o pgvector com o contrato já ingerido).

Uso (com `UTILIZAR_RAG=1`, `POSTGRES_URL` e `OPENAI_API_KEY` no `.env`, e após `POST /ingest/start`):

    python tests/evals/run_rag_evals.py [--k 5]

Mede o `recall@k` (algum dos k trechos recuperados pertence à seção esperada ou traz uma das
cláusulas esperadas) e o melhor score das perguntas fora do assunto, para calibrar
`RAG_SCORE_MINIMO`. Resultados em `tests/evals/resultados/` (ignorado pelo Git).
Meta inicial: recall@5 ≥ 0,85.
"""

import argparse
import asyncio
import json
import statistics
from datetime import datetime
from pathlib import Path

from card_agent.configuracao import obter_configuracoes
from card_agent.rag.fabrica import abrir_rag
from card_agent.rag.modelos import Trecho

DATASET = Path(__file__).parent / "rag_dataset.jsonl"
RESULTADOS = Path(__file__).parent / "resultados"
META_RECALL = 0.85


def acertou(trechos: list[Trecho], secoes: list[str], clausulas: list[str]) -> bool:
    """Algum trecho está em uma seção esperada (prefixo ou nome) ou traz uma cláusula esperada."""
    for trecho in trechos:
        if any(trecho.secao.startswith(s) or s in trecho.secao for s in secoes):
            return True
        if set(clausulas) & set(trecho.clausulas):
            return True
    return False


async def executar(k: int) -> int:
    config = obter_configuracoes()
    if config.utilizar_rag != 1:
        raise SystemExit("Defina UTILIZAR_RAG=1 para rodar o eval.")
    # Limiar zero e top-k do eval: queremos os scores brutos.
    config = config.model_copy(update={"rag_score_minimo": 0.0, "rag_top_k": k})

    casos = [
        json.loads(linha) for linha in DATASET.read_text(encoding="utf-8").splitlines() if linha
    ]
    async with abrir_rag(config) as rag:
        assert rag is not None
        status = await rag.servico_ingestao.status()
        if status.ativa is None or not status.compativel:
            raise SystemExit(
                "Não há ingestão ativa e compatível: rode POST /ingest/start primeiro."
            )
        detalhes = []
        for caso in casos:
            trechos = await rag.recuperador.recuperar(caso["pergunta"])
            detalhes.append(
                {
                    **caso,
                    "melhor_score": trechos[0].score if trechos else 0.0,
                    "recuperados": [
                        {
                            "secao": t.secao,
                            "clausulas": list(t.clausulas),
                            "score": round(t.score, 3),
                        }
                        for t in trechos
                    ],
                    "acerto": acertou(
                        trechos, caso["secoes_esperadas"], caso["clausulas_esperadas"]
                    )
                    if not caso["fora_do_assunto"]
                    else None,
                }
            )

    sobre_contrato = [d for d in detalhes if not d["fora_do_assunto"]]
    fora = [d for d in detalhes if d["fora_do_assunto"]]
    recall = sum(1 for d in sobre_contrato if d["acerto"]) / len(sobre_contrato)
    score_acertos = [d["melhor_score"] for d in sobre_contrato]
    score_fora = [d["melhor_score"] for d in fora]
    resumo = {
        "k": k,
        "perguntas": len(sobre_contrato),
        f"recall@{k}": round(recall, 3),
        "melhor_score_mediano_sobre_contrato": round(statistics.median(score_acertos), 3),
        "melhor_score_maximo_fora_do_assunto": round(max(score_fora), 3) if score_fora else None,
        "rag_score_minimo_configurado": config.rag_score_minimo,
        "erros": [d["pergunta"] for d in sobre_contrato if not d["acerto"]],
    }
    RESULTADOS.mkdir(exist_ok=True)
    arquivo = RESULTADOS / f"rag_{datetime.now():%Y%m%d_%H%M%S}.json"
    arquivo.write_text(
        json.dumps({"resumo": resumo, "detalhes": detalhes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    print(f"Detalhes em {arquivo}")
    return 0 if recall >= META_RECALL else 1


if __name__ == "__main__":
    analisador = argparse.ArgumentParser(description=__doc__)
    analisador.add_argument("--k", type=int, default=5)
    raise SystemExit(asyncio.run(executar(analisador.parse_args().k)))
