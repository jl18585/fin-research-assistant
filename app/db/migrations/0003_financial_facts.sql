-- Numbers the companies themselves tagged in XBRL (SEC "company concept" API),
-- kept beside the parsed text as an independent source for checking figures
-- (requirement R1.8).  Only facts reported in a filing of the corpus are loaded,
-- so every row points at a document.

CREATE TABLE financial_facts (
    id            bigserial PRIMARY KEY,
    document_id   bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ticker        text NOT NULL,
    taxonomy      text NOT NULL,                  -- us-gaap
    concept       text NOT NULL,                  -- Revenues, Assets, ...
    unit          text NOT NULL,                  -- USD, USD/shares
    period_start  date,                           -- NULL for a balance-sheet date
    period_end    date NOT NULL,
    value         numeric NOT NULL,               -- as filed, not scaled
    accession     text NOT NULL,
    frame         text,                           -- SEC calendar frame, when assigned
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX financial_facts_once
    ON financial_facts (document_id, concept, unit, period_end, COALESCE(period_start, period_end));
CREATE INDEX financial_facts_lookup ON financial_facts (ticker, concept, period_end);
