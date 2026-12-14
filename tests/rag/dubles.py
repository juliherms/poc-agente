"""Dublês do RAG: embeddings por palavras, repositório em memória e recuperador falso."""

import asyncio
import hashlib
import math
import re
import threading
import unicodedata
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from card_agent.configuracao import Configuracoes
from card_agent.rag.fabrica import Rag, montar_rag
from card_agent.rag.modelos import (
    IngestaoEmAndamento,
    RegistroIngestao,
    Trecho,
    TrechoDividido,
)

_PALAVRA = re.compile(r"[a-z0-9]{4,}")


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sem_acento.lower()


class EmbeddingsPorPalavras:
    """Embeddings determinísticos por *bag of words*, sem rede.

    Cada palavra (4+ letras, sem acento) soma 1 em uma posição do vetor derivada do hash;
    o vetor é normalizado. Textos que compartilham palavras ficam próximos.
    """

    def __init__(
        self,
        dimensoes: int = 256,
        *,
        falhar_no_lote: int | None = None,
        erro: Exception | None = None,
    ) -> None:
        self.dimensoes = dimensoes
        self.falhar_no_lote = falhar_no_lote
        self.erro = erro or RuntimeError("falha simulada nos embeddings")
        self.chamadas_documentos = 0
        self.chamadas_consultas = 0
        self.textos_documentos: list[str] = []
        self.textos_consultas: list[str] = []
        self.tamanhos_lotes: list[int] = []
        # Se definido, `aembed_documents` espera `portao.set()` (threading: os testes de API
        # rodam o app em outro thread).
        self.portao: threading.Event | None = None
        self.erro_consulta: Exception | None = None  # se definido, `aembed_query` levanta

    def vetor(self, texto: str) -> list[float]:
        v = [0.0] * self.dimensoes
        for palavra in _PALAVRA.findall(_normalizar(texto)):
            indice = int(hashlib.md5(palavra.encode()).hexdigest(), 16) % self.dimensoes
            v[indice] += 1.0
        norma = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norma for x in v]

    async def aembed_documents(self, textos: list[str]) -> list[list[float]]:
        self.chamadas_documentos += 1
        self.tamanhos_lotes.append(len(textos))
        while self.portao is not None and not self.portao.is_set():
            await asyncio.sleep(0.01)
        if self.falhar_no_lote is not None and self.chamadas_documentos >= self.falhar_no_lote:
            raise self.erro
        self.textos_documentos.extend(textos)
        return [self.vetor(t) for t in textos]

    async def aembed_query(self, texto: str) -> list[float]:
        self.chamadas_consultas += 1
        self.textos_consultas.append(texto)
        if self.erro_consulta is not None:
            raise self.erro_consulta
        return self.vetor(texto)


def _cosseno(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class RepositorioEmMemoria:
    """Mesma interface do `RepositorioContrato`, com listas e cosseno em Python."""

    def __init__(self) -> None:
        self.ingestoes: dict[UUID, RegistroIngestao] = {}
        self._ordem: list[UUID] = []
        self.linhas: list[tuple[int, UUID, TrechoDividido, list[float]]] = []
        self._proximo_id = 1
        self.saudavel = True
        self.falhar_busca = False
        self.falhar_obter = False
        self.falhar_inserir = False
        self.falhar_conexao = False  # simula Postgres fora do ar
        self.chamadas: list[str] = []
        self.dimensao_coluna: int | None = None

    def _verificar(self, nome: str) -> None:
        self.chamadas.append(nome)
        if self.falhar_conexao:
            raise ConnectionError("postgres fora do ar")

    async def garantir_esquema(self, dimensoes: int) -> None:
        self._verificar("garantir_esquema")
        if self.dimensao_coluna is None:
            self.dimensao_coluna = dimensoes

    async def dimensao_da_coluna(self) -> int | None:
        return self.dimensao_coluna

    async def marcar_orfas_como_falhas(self) -> int:
        n = 0
        for registro in self.ingestoes.values():
            if registro.status == "running":
                registro.status, registro.erro = "failed", "ProcessoInterrompido"
                n += 1
        return n

    async def verificar_saude(self) -> bool:
        return self.saudavel and not self.falhar_conexao

    async def obter_ativa(self) -> RegistroIngestao | None:
        self._verificar("obter_ativa")
        return next((r for r in self.ingestoes.values() if r.ativa), None)

    async def obter_ultima(self) -> RegistroIngestao | None:
        self._verificar("obter_ultima")
        return self.ingestoes[self._ordem[-1]] if self._ordem else None

    async def criar_ingestao(self, registro: RegistroIngestao) -> None:
        self._verificar("criar_ingestao")
        if any(r.status == "running" for r in self.ingestoes.values()):
            raise IngestaoEmAndamento
        self.ingestoes[registro.id] = registro
        self._ordem.append(registro.id)

    async def inserir_trechos(
        self,
        ingestao_id: UUID,
        trechos: Sequence[TrechoDividido],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        self._verificar("inserir_trechos")
        if self.falhar_inserir:
            raise OSError("falha simulada ao gravar")
        for trecho, vetor in zip(trechos, embeddings, strict=True):
            self.linhas.append((self._proximo_id, ingestao_id, trecho, list(vetor)))
            self._proximo_id += 1

    async def ativar(self, ingestao_id: UUID, total_chunks: int, total_tokens: int) -> None:
        self._verificar("ativar")
        for registro in self.ingestoes.values():
            registro.ativa = False
        novo = self.ingestoes[ingestao_id]
        novo.ativa, novo.status = True, "succeeded"
        novo.total_chunks, novo.total_tokens = total_chunks, total_tokens
        self.linhas = [linha for linha in self.linhas if linha[1] == ingestao_id]

    async def falhar(self, ingestao_id: UUID, erro: str) -> None:
        self.linhas = [linha for linha in self.linhas if linha[1] != ingestao_id]
        registro = self.ingestoes[ingestao_id]
        registro.status, registro.erro = "failed", erro

    async def buscar(
        self, embedding: Sequence[float], k: int, modelo: str, dimensoes: int
    ) -> list[Trecho]:
        self._verificar("buscar")
        if self.falhar_busca:
            raise OSError("falha simulada na busca")
        ativa = next((r for r in self.ingestoes.values() if r.ativa), None)
        if ativa is None or ativa.modelo_embedding != modelo or ativa.dimensoes != dimensoes:
            return []
        candidatos = [
            Trecho(id, t.secao, t.clausulas, t.conteudo, _cosseno(embedding, vetor))
            for id, ingestao, t, vetor in self.linhas
            if ingestao == ativa.id
        ]
        return sorted(candidatos, key=lambda c: c.score, reverse=True)[:k]

    async def obter_trechos(self, ids: Sequence[int]) -> list[Trecho]:
        self._verificar("obter_trechos")
        if self.falhar_obter:
            raise OSError("falha simulada na leitura")
        por_id = {id: Trecho(id, t.secao, t.clausulas, t.conteudo) for id, _, t, _ in self.linhas}
        return [por_id[i] for i in ids if i in por_id]

    async def fechar(self) -> None:
        return None

    def trechos_da_ingestao(self, ingestao_id: UUID) -> list[TrechoDividido]:
        return [t for _, ing, t, _ in self.linhas if ing == ingestao_id]


class RecuperadorFalso:
    """Devolve trechos fixos e registra as consultas recebidas."""

    def __init__(self, trechos: list[Trecho] | None = None) -> None:
        self.trechos = trechos or []
        self.consultas: list[tuple[str, str | None]] = []
        self.chamadas_obter: list[list[int]] = []

    async def recuperar(self, pergunta: str, pergunta_anterior: str | None = None) -> list[Trecho]:
        self.consultas.append((pergunta, pergunta_anterior))
        return list(self.trechos)

    async def obter_trechos(self, ids: Sequence[int]) -> list[Trecho]:
        self.chamadas_obter.append(list(ids))
        return [t for t in self.trechos if t.id in ids]


def abridor_rag_falso(repositorio: RepositorioEmMemoria, embeddings: Any) -> Any:
    """Substitui `abrir_rag` nos testes de API: mesma montagem, sem Postgres."""

    @asynccontextmanager
    async def _abrir(config: Configuracoes) -> AsyncIterator[Rag | None]:
        if config.utilizar_rag == 0:
            yield None
            return
        rag = await montar_rag(config, repositorio, embeddings)
        try:
            yield rag
        finally:
            await rag.servico_ingestao.encerrar()

    return _abrir


async def ingerir(
    config: Configuracoes,
    repositorio: RepositorioEmMemoria,
    embeddings: Any,
    *,
    forcar: bool = True,
) -> Rag:
    """Monta o RAG sobre os dublês e ingere o contrato real, esperando terminar."""
    rag = await montar_rag(config, repositorio, embeddings)
    await rag.servico_ingestao.iniciar(forcar=forcar)
    await rag.servico_ingestao.aguardar()
    return rag
