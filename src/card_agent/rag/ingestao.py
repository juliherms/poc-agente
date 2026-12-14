"""Serviço de ingestão: ler → dividir → embeddings → gravar → ativar (troca atômica)."""

import asyncio
import hashlib
import time
from datetime import UTC
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import structlog

from card_agent.configuracao import Configuracoes
from card_agent.rag.divisor import dividir_documento
from card_agent.rag.modelos import (
    ArquivoAusente,
    ErroIngestao,
    RagIndisponivel,
    RegistroIngestao,
    ResultadoInicio,
    StatusDaIngestao,
)
from card_agent.rag.repositorio import RepositorioContrato

_log = structlog.get_logger("ingestao")


class ServicoIngestao:
    """Orquestra a ingestão do contrato. Uma instância por processo."""

    def __init__(
        self, config: Configuracoes, repositorio: RepositorioContrato, embeddings: Any
    ) -> None:
        self._config = config
        self._repositorio = repositorio
        self._embeddings = embeddings
        # O event loop só guarda referência fraca das tarefas: mantemos as nossas.
        self._tarefas: set[asyncio.Task[None]] = set()

    def _ler_arquivo(self) -> bytes:
        try:
            return Path(self._config.rag_arquivo).read_bytes()
        except OSError:
            raise ArquivoAusente from None

    def _compativel(self, registro: RegistroIngestao) -> bool:
        c = self._config
        return (
            registro.modelo_embedding == c.openai_embedding_model
            and registro.dimensoes == c.embedding_dimensoes
        )

    def _mesmos_parametros(self, registro: RegistroIngestao, hash_sha256: str) -> bool:
        c = self._config
        return (
            self._compativel(registro)
            and registro.hash_sha256 == hash_sha256
            and registro.chunk_tokens == c.rag_chunk_tokens
            and registro.chunk_sobreposicao == c.rag_chunk_sobreposicao
        )

    async def iniciar(self, *, forcar: bool = False) -> ResultadoInicio:
        conteudo = self._ler_arquivo()
        hash_sha256 = hashlib.sha256(conteudo).hexdigest()
        arquivo = self._config.rag_arquivo.as_posix()
        try:
            ativa = await self._repositorio.obter_ativa()
            if ativa is not None and not forcar and self._mesmos_parametros(ativa, hash_sha256):
                return ResultadoInicio(
                    job_id=ativa.id,
                    status="skipped",
                    arquivo=arquivo,
                    motivo=(
                        "Documento já ingerido com os mesmos parâmetros. "
                        "Use force=true para reingerir."
                    ),
                )
            registro = RegistroIngestao(
                id=uuid4(),
                arquivo=arquivo,
                hash_sha256=hash_sha256,
                modelo_embedding=self._config.openai_embedding_model,
                dimensoes=self._config.embedding_dimensoes,
                chunk_tokens=self._config.rag_chunk_tokens,
                chunk_sobreposicao=self._config.rag_chunk_sobreposicao,
            )
            await self._repositorio.criar_ingestao(registro)  # índice único: 1 job `running`
        except ErroIngestao:
            raise
        except Exception as erro:
            raise RagIndisponivel from erro

        tarefa = asyncio.create_task(self._executar(registro.id, conteudo))
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)
        # `iniciada_em` é definida pelo banco; para a resposta basta o instante local.
        from datetime import datetime

        return ResultadoInicio(
            job_id=registro.id,
            status="running",
            arquivo=arquivo,
            iniciada_em=datetime.now(UTC),
        )

    async def _executar(self, job_id: UUID, conteudo: bytes) -> None:
        inicio = time.perf_counter()
        _log.info("ingestao_iniciada", job_id=str(job_id))
        try:
            texto = conteudo.decode("utf-8")
            trechos = await asyncio.to_thread(
                dividir_documento,
                texto,
                chunk_tokens=self._config.rag_chunk_tokens,
                sobreposicao=self._config.rag_chunk_sobreposicao,
            )
            if not trechos:
                raise ValueError("documento sem trechos")

            vetores: list[list[float]] = []
            lote = self._config.ingest_lote_embedding
            for i in range(0, len(trechos), lote):
                parte = [t.texto_embedding for t in trechos[i : i + lote]]
                vetores.extend(await self._embeddings.aembed_documents(parte))
            if any(len(v) != self._config.embedding_dimensoes for v in vetores):
                raise ValueError("dimensão do embedding diverge da configuração")

            await self._repositorio.inserir_trechos(job_id, trechos, vetores)
            total_tokens = sum(t.tokens for t in trechos)
            await self._repositorio.ativar(job_id, len(trechos), total_tokens)
            _log.info(
                "ingestao_concluida",
                job_id=str(job_id),
                chunks=len(trechos),
                tokens=total_tokens,
                duracao_ms=int((time.perf_counter() - inicio) * 1000),
                status="succeeded",
            )
        except BaseException as erro:
            _log.error(
                "ingestao_falhou",
                job_id=str(job_id),
                tipo_erro=type(erro).__name__,
                duracao_ms=int((time.perf_counter() - inicio) * 1000),
                status="failed",
            )
            try:
                await asyncio.shield(self._repositorio.falhar(job_id, type(erro).__name__))
            except Exception as erro_limpeza:  # noqa: BLE001
                _log.error("ingestao_limpeza_falhou", tipo_erro=type(erro_limpeza).__name__)
            if isinstance(erro, asyncio.CancelledError):
                raise

    async def status(self) -> StatusDaIngestao:
        try:
            ultima = await self._repositorio.obter_ultima()
            ativa = await self._repositorio.obter_ativa()
        except Exception as erro:
            raise RagIndisponivel from erro
        return StatusDaIngestao(
            ultima=ultima,
            ativa=ativa,
            compativel=ativa is not None and self._compativel(ativa),
        )

    async def aguardar(self) -> None:
        """Espera as ingestões em andamento terminarem (usado nos testes)."""
        if self._tarefas:
            await asyncio.gather(*self._tarefas, return_exceptions=True)

    async def encerrar(self) -> None:
        """Cancela as ingestões em andamento (encerramento da aplicação)."""
        tarefas = list(self._tarefas)
        for tarefa in tarefas:
            tarefa.cancel()
        if tarefas:
            await asyncio.gather(*tarefas, return_exceptions=True)
