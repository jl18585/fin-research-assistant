"""Text embedding behind a small interface.

`FastEmbedEmbedder` runs BAAI/bge-small-en-v1.5 (384 dimensions) on CPU through
ONNX Runtime.  Queries get the instruction prefix the BGE authors specify for
retrieval; passages do not.  Inputs longer than the model's 512-token window
are truncated by the model, so only the start of a long table is embedded.

`HashingEmbedder` is a deterministic stand-in for tests: no model, no meaning
beyond shared words.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol, Sequence

DIM = 384
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    name: str
    dim: int

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", batch_size: int = 32):
        from fastembed import TextEmbedding
        import fastembed

        self._model = TextEmbedding(model_name=model)
        self.name = f"{model} (fastembed {fastembed.__version__})"
        self.dim = DIM
        self.batch_size = batch_size

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(x) for x in v] for v in self._model.embed(list(texts), batch_size=self.batch_size)]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_passages([BGE_QUERY_PREFIX + text])[0]


class HashingEmbedder:
    name = "hashing-test-embedder"
    dim = DIM

    def _one(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for w in re.findall(r"[a-z0-9]+", text.lower()):
            h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=4).digest(), "big")
            v[h % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._one(text)
