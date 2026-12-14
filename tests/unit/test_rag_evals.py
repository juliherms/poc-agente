"""Sanidade do dataset e da métrica dos evals de RAG (sem rede)."""

import json
from pathlib import Path

from tests.evals.run_rag_evals import DATASET, acertou

from card_agent.rag.modelos import Trecho


class TestDatasetDeEvalsRag:
    def test_tem_ao_menos_30_perguntas_sobre_o_contrato(self) -> None:
        casos = [
            json.loads(linha) for linha in Path(DATASET).read_text(encoding="utf-8").splitlines()
        ]
        sobre = [c for c in casos if not c["fora_do_assunto"]]
        assert len(sobre) >= 30
        assert all(c["secoes_esperadas"] or c["clausulas_esperadas"] for c in sobre)
        assert any(c["fora_do_assunto"] for c in casos)

    def test_metrica_de_acerto(self) -> None:
        trecho = Trecho(1, "VIII. ANUIDADE E TARIFAS", ("8.1",), "x")
        assert acertou([trecho], ["VIII."], [])
        assert acertou([trecho], [], ["8.1"])
        assert not acertou([trecho], ["IX."], ["9.6"])
        assert not acertou([], ["VIII."], [])
