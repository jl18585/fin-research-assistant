-- V4: term frequencies per chunk, kept as rows.
--
-- BM25 needs how often each query word occurs in each candidate chunk.  The first implementation
-- read that out of the chunk's tsvector at query time, unpacking every word of every candidate
-- (about 90 words per chunk) to keep the handful the question uses.  Under load that unpacking was
-- most of a request's time outside the model call (reports/v4a-*.md).  Here the same numbers are
-- written once, when a chunk is stored, and BM25 reads only the rows of the question's words.
-- The numbers are taken from the same tsvector, so scores do not change.

CREATE TABLE chunk_terms (
    chunk_id  bigint NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    lexeme    text NOT NULL,
    tf        integer NOT NULL,
    PRIMARY KEY (chunk_id, lexeme)
);
CREATE INDEX chunk_terms_lexeme_idx ON chunk_terms (lexeme, chunk_id) INCLUDE (tf);

CREATE FUNCTION chunk_terms_fill() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        DELETE FROM chunk_terms WHERE chunk_id = NEW.id;
    END IF;
    INSERT INTO chunk_terms (chunk_id, lexeme, tf)
    SELECT NEW.id, u.lexeme, cardinality(u.positions) FROM unnest(NEW.tsv) AS u;
    RETURN NULL;
END $$;

CREATE TRIGGER chunks_terms_insert AFTER INSERT ON chunks
    FOR EACH ROW EXECUTE FUNCTION chunk_terms_fill();
CREATE TRIGGER chunks_terms_update AFTER UPDATE OF text ON chunks
    FOR EACH ROW EXECUTE FUNCTION chunk_terms_fill();

INSERT INTO chunk_terms (chunk_id, lexeme, tf)
SELECT c.id, u.lexeme, cardinality(u.positions) FROM chunks c CROSS JOIN LATERAL unnest(c.tsv) AS u;
ANALYZE chunk_terms;
