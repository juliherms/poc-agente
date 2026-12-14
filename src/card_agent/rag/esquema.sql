CREATE TABLE IF NOT EXISTS ingestoes (
    id                  uuid PRIMARY KEY,
    arquivo             text        NOT NULL,
    hash_sha256         text        NOT NULL,
    modelo_embedding    text        NOT NULL,
    dimensoes           integer     NOT NULL,
    chunk_tokens        integer     NOT NULL,
    chunk_sobreposicao  integer     NOT NULL,
    status              text        NOT NULL CHECK (status IN ('running','succeeded','failed')),
    ativa               boolean     NOT NULL DEFAULT false,
    total_chunks        integer,
    total_tokens        integer,
    erro                text,
    iniciada_em         timestamptz NOT NULL DEFAULT now(),
    concluida_em        timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_ingestao_ativa ON ingestoes ((true)) WHERE ativa;
CREATE UNIQUE INDEX IF NOT EXISTS ux_ingestao_em_andamento ON ingestoes ((true)) WHERE status = 'running';

CREATE TABLE IF NOT EXISTS chunks_contrato (
    id           bigserial PRIMARY KEY,
    ingestao_id  uuid        NOT NULL REFERENCES ingestoes(id) ON DELETE CASCADE,
    ordem        integer     NOT NULL,
    parte        text        NOT NULL,
    secao        text        NOT NULL,
    clausulas    text[]      NOT NULL DEFAULT '{}',
    conteudo     text        NOT NULL,
    tokens       integer     NOT NULL,
    embedding    vector({dimensoes}) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_chunks_ingestao ON chunks_contrato (ingestao_id);
CREATE INDEX IF NOT EXISTS ix_chunks_embedding ON chunks_contrato USING hnsw (embedding vector_cosine_ops);
