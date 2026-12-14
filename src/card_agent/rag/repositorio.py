"""Acesso ao PostgreSQL (asyncpg + pgvector). Todo o SQL do RAG fica neste módulo."""

from collections.abc import Sequence
from datetime import UTC, datetime
from importlib import resources
from typing import Any, Protocol
from uuid import UUID

from card_agent.rag.modelos import (
    IngestaoEmAndamento,
    RegistroIngestao,
    Trecho,
    TrechoDividido,
)


class RepositorioContrato(Protocol):
    """Interface usada pela ingestão e pela recuperação (há um dublê em memória nos testes)."""

    async def garantir_esquema(self, dimensoes: int) -> None: ...
    async def dimensao_da_coluna(self) -> int | None: ...
    async def marcar_orfas_como_falhas(self) -> int: ...
    async def verificar_saude(self) -> bool: ...
    async def obter_ativa(self) -> RegistroIngestao | None: ...
    async def obter_ultima(self) -> RegistroIngestao | None: ...
    async def criar_ingestao(self, registro: RegistroIngestao) -> None: ...
    async def inserir_trechos(
        self,
        ingestao_id: UUID,
        trechos: Sequence[TrechoDividido],
        embeddings: Sequence[Sequence[float]],
    ) -> None: ...
    async def ativar(self, ingestao_id: UUID, total_chunks: int, total_tokens: int) -> None: ...
    async def falhar(self, ingestao_id: UUID, erro: str) -> None: ...
    async def buscar(
        self, embedding: Sequence[float], k: int, modelo: str, dimensoes: int
    ) -> list[Trecho]: ...
    async def obter_trechos(self, ids: Sequence[int]) -> list[Trecho]: ...
    async def fechar(self) -> None: ...


_COLUNAS = (
    "id, arquivo, hash_sha256, modelo_embedding, dimensoes, chunk_tokens, chunk_sobreposicao, "
    "status, ativa, total_chunks, total_tokens, erro, iniciada_em, concluida_em"
)


def _registro(linha: Any) -> RegistroIngestao:
    return RegistroIngestao(
        id=linha["id"],
        arquivo=linha["arquivo"],
        hash_sha256=linha["hash_sha256"],
        modelo_embedding=linha["modelo_embedding"],
        dimensoes=linha["dimensoes"],
        chunk_tokens=linha["chunk_tokens"],
        chunk_sobreposicao=linha["chunk_sobreposicao"],
        status=linha["status"],
        ativa=linha["ativa"],
        total_chunks=linha["total_chunks"],
        total_tokens=linha["total_tokens"],
        erro=linha["erro"],
        iniciada_em=linha["iniciada_em"],
        concluida_em=linha["concluida_em"],
    )


def _trecho(linha: Any) -> Trecho:
    return Trecho(
        id=linha["id"],
        secao=linha["secao"],
        clausulas=tuple(linha["clausulas"]),
        conteudo=linha["conteudo"],
        score=float(linha["score"]) if "score" in linha.keys() else 0.0,  # noqa: SIM118 - Record compara valores com `in`
    )


class RepositorioPostgres:
    """Implementação sobre um pool `asyncpg` (com o tipo `vector` registrado)."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def garantir_esquema(self, dimensoes: int) -> None:
        sql = (
            resources.files("card_agent.rag")
            .joinpath("esquema.sql")
            .read_text(encoding="utf-8")
            .replace("{dimensoes}", str(int(dimensoes)))
        )
        async with self._pool.acquire() as conexao:
            await conexao.execute(sql)

    async def dimensao_da_coluna(self) -> int | None:
        async with self._pool.acquire() as conexao:
            # Para `vector(N)`, `atttypmod` guarda N.
            valor = await conexao.fetchval(
                "SELECT a.atttypmod FROM pg_attribute a "
                "WHERE a.attrelid = to_regclass('chunks_contrato') "
                "AND a.attname = 'embedding' AND NOT a.attisdropped"
            )
        return int(valor) if valor is not None and valor > 0 else None

    async def marcar_orfas_como_falhas(self) -> int:
        async with self._pool.acquire() as conexao:
            resultado: str = await conexao.execute(
                "UPDATE ingestoes SET status = 'failed', erro = 'ProcessoInterrompido', "
                "concluida_em = now() WHERE status = 'running'"
            )
        return int(resultado.split()[-1])

    async def verificar_saude(self) -> bool:
        try:
            async with self._pool.acquire() as conexao:
                return bool(await conexao.fetchval("SELECT 1") == 1)
        except Exception:  # noqa: BLE001 - qualquer falha significa não saudável
            return False

    async def obter_ativa(self) -> RegistroIngestao | None:
        async with self._pool.acquire() as conexao:
            linha = await conexao.fetchrow(f"SELECT {_COLUNAS} FROM ingestoes WHERE ativa")
        return _registro(linha) if linha else None

    async def obter_ultima(self) -> RegistroIngestao | None:
        async with self._pool.acquire() as conexao:
            linha = await conexao.fetchrow(
                f"SELECT {_COLUNAS} FROM ingestoes ORDER BY iniciada_em DESC LIMIT 1"
            )
        return _registro(linha) if linha else None

    async def criar_ingestao(self, registro: RegistroIngestao) -> None:
        import asyncpg

        try:
            async with self._pool.acquire() as conexao:
                await conexao.execute(
                    "INSERT INTO ingestoes (id, arquivo, hash_sha256, modelo_embedding, dimensoes, "
                    "chunk_tokens, chunk_sobreposicao, status) VALUES ($1,$2,$3,$4,$5,$6,$7,'running')",
                    registro.id,
                    registro.arquivo,
                    registro.hash_sha256,
                    registro.modelo_embedding,
                    registro.dimensoes,
                    registro.chunk_tokens,
                    registro.chunk_sobreposicao,
                )
        except asyncpg.UniqueViolationError:
            raise IngestaoEmAndamento from None

    async def inserir_trechos(
        self,
        ingestao_id: UUID,
        trechos: Sequence[TrechoDividido],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        import numpy as np

        linhas = [
            (
                ingestao_id,
                t.ordem,
                t.parte,
                t.secao,
                list(t.clausulas),
                t.conteudo,
                t.tokens,
                np.asarray(e, dtype=np.float32),
            )
            for t, e in zip(trechos, embeddings, strict=True)
        ]
        async with self._pool.acquire() as conexao:
            await conexao.executemany(
                "INSERT INTO chunks_contrato (ingestao_id, ordem, parte, secao, clausulas, "
                "conteudo, tokens, embedding) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
                linhas,
            )

    async def ativar(self, ingestao_id: UUID, total_chunks: int, total_tokens: int) -> None:
        agora = datetime.now(UTC)
        async with self._pool.acquire() as conexao, conexao.transaction():
            await conexao.execute("UPDATE ingestoes SET ativa = false WHERE ativa")
            await conexao.execute(
                "UPDATE ingestoes SET ativa = true, status = 'succeeded', total_chunks = $2, "
                "total_tokens = $3, concluida_em = $4 WHERE id = $1",
                ingestao_id,
                total_chunks,
                total_tokens,
                agora,
            )
            await conexao.execute(
                "DELETE FROM chunks_contrato WHERE ingestao_id <> $1", ingestao_id
            )

    async def falhar(self, ingestao_id: UUID, erro: str) -> None:
        async with self._pool.acquire() as conexao, conexao.transaction():
            await conexao.execute("DELETE FROM chunks_contrato WHERE ingestao_id = $1", ingestao_id)
            await conexao.execute(
                "UPDATE ingestoes SET status = 'failed', erro = $2, concluida_em = now() "
                "WHERE id = $1",
                ingestao_id,
                erro,
            )

    async def buscar(
        self, embedding: Sequence[float], k: int, modelo: str, dimensoes: int
    ) -> list[Trecho]:
        import numpy as np

        async with self._pool.acquire() as conexao:
            linhas = await conexao.fetch(
                "SELECT c.id, c.secao, c.clausulas, c.conteudo, "
                "1 - (c.embedding <=> $1) AS score "
                "FROM chunks_contrato c JOIN ingestoes i ON i.id = c.ingestao_id AND i.ativa "
                "WHERE i.modelo_embedding = $3 AND i.dimensoes = $4 "
                "ORDER BY c.embedding <=> $1 LIMIT $2",
                np.asarray(embedding, dtype=np.float32),
                k,
                modelo,
                dimensoes,
            )
        return [_trecho(linha) for linha in linhas]

    async def obter_trechos(self, ids: Sequence[int]) -> list[Trecho]:
        if not ids:
            return []
        async with self._pool.acquire() as conexao:
            linhas = await conexao.fetch(
                "SELECT id, secao, clausulas, conteudo FROM chunks_contrato WHERE id = ANY($1::bigint[])",
                list(ids),
            )
        por_id = {linha["id"]: _trecho(linha) for linha in linhas}
        return [por_id[i] for i in ids if i in por_id]

    async def fechar(self) -> None:
        await self._pool.close()
