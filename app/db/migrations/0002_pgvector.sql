-- requires-extension: vector
-- Dense retrieval (plan A2.2).  384 dimensions = BAAI/bge-small-en-v1.5; a
-- different embedding model needs a new migration, on purpose: vectors from
-- two models must never share a column.

CREATE EXTENSION IF NOT EXISTS vector;
ALTER TABLE chunks ADD COLUMN embedding vector(384);
ALTER TABLE chunks ADD COLUMN embedding_model text;
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
