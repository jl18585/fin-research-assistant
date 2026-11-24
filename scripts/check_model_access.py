"""One tiny model call to confirm the API key and model id work, before a long
run spends ten minutes getting to its first real call.  Prints the outcome,
never the key.  Exit 0 = usable, 1 = rejected or unreachable.

    python scripts/check_model_access.py [model]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.llm.client import AnthropicClient, LLMError    # noqa: E402


def main() -> int:
    model = sys.argv[1] if len(sys.argv) > 1 else "claude-haiku-5-5"
    try:
        r = AnthropicClient(model, max_attempts=2).complete("Reply with the single word OK.", "ping", max_tokens=200)
    except LLMError as exc:
        print(f"model access FAILED for {model}: {exc}")
        return 1
    print(f"model access ok: {r.model}, {r.tokens_in} tokens in, {r.tokens_out} out, {r.latency_ms} ms, "
          f"stop_reason={r.stop_reason}, reply={r.text.strip()[:20]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
