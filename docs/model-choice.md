# Model choices

## Generation model: Claude Haiku 5.5 (`claude-haiku-5-5`)

- Decided by and on: the project lead, 2026-11-23.
- Price (public price list as looked up on 2026-11-23): for prompts of up to 100,000 tokens, $0.10 per million input tokens and $0.50 per million output tokens.
  The price table in the code is `PRICES` in `app/llm/client.py`; cost is computed from the token counts the API returns.
- Budget: the whole-project estimate confirmed by the project lead is about $6. Report before cumulative spend gets close to that figure; do not exceed it on my own.
  Each evaluation run also has a `--budget-usd` cap (default $1) and stops when it is passed.
- Spent (as of 2026-11-23): $0.156, seven rounds of the 20-question evaluation, 133 calls. About $0.022 per round.
- API constraints (from the Haiku 5.5 migration notes): non-default temperature / top_p / top_k are not accepted; adaptive thinking is on by default,
  so the first content block of a reply may be thinking, and the answer is read from the block with `type == "text"`; thinking tokens count as output tokens.
- Effect on evaluation: the temperature cannot be set to 0, so repeated runs of the same question may differ. V0 runs each question once;
  comparing two configurations requires repeated runs and reporting the spread.
  Measured: in two runs of the same configuration with identical input, 1 of 20 questions was graded differently (`reports/v0-acceptance.md` 4.5).

## Embedding model: BAAI/bge-small-en-v1.5 (384 dimensions)

- Run through fastembed (ONNX, CPU); the version is recorded in each run's `run.json` and in `model_configs.embedding_model`.
- Queries get the retrieval prefix BGE prescribes, passages do not. Input beyond 512 tokens is truncated by the model, so only the start of a long table is embedded.
- Why this one: it processes the V0 corpus in a few minutes on CPU, needs no GPU and incurs no API cost. It has not been compared with other embedding models.
