-- Who asked: an API user's name, or 'public' for a visitor of the public demo.  The demo's daily
-- spending cap is the sum of `cost` over today's 'public' rows, so it holds across restarts.
ALTER TABLE answers ADD COLUMN asked_by text;
CREATE INDEX answers_public_spend_idx ON answers (created_at) WHERE asked_by = 'public';
