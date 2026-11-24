-- requires-extension: vector
-- Sentence windows: a second, finer set of embeddings for text chunks.
-- A 400-token chunk gets one vector for everything it says; a question about one
-- of its sentences ("was retention high?") is far from that vector.  A window is
-- a few consecutive sentences of a chunk; the search scores a chunk by its best
-- window (or by its own vector, whichever is closer) and returns the chunk.
-- No ANN index: the search is exact over the filings in scope.

CREATE TABLE chunk_windows (
    id           bigserial PRIMARY KEY,
    chunk_id     bigint NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    document_id  bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq          integer NOT NULL,
    text         text NOT NULL,
    embedding    vector(384) NOT NULL,
    embedding_model text NOT NULL,
    UNIQUE (chunk_id, seq)
);
CREATE INDEX chunk_windows_document_idx ON chunk_windows (document_id);
