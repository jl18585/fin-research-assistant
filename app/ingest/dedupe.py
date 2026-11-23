"""File-level and chunk-level duplicate detection.

File level: sha256 of the raw bytes (documents.sha256 is UNIQUE).

Chunk level: consecutive 10-Qs repeat long passages almost verbatim.  Policy:
* inside one document, an exact repeat (after normalisation) is dropped —
  that is table-of-contents / header noise;
* across documents nothing is dropped, because a period-filtered search must
  still find each filing's own copy.  Near-duplicates get a shared
  `dup_group` so retrieval can collapse them when filling the top-k.

Two chunks are near-duplicates only if their word shingles overlap strongly
AND they contain the same numbers: "revenue was 5.1 billion" and "revenue was
5.4 billion" are different facts, however similar the wording.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

_WS = re.compile(r"\s+")
_WORD = re.compile(r"[a-z]+|\d+(?:[.,]\d+)*")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, block: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(block):
            h.update(chunk)
    return h.hexdigest()


def normalize(text: str) -> str:
    return _WS.sub(" ", text).strip().casefold()


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode()).hexdigest()


def _shingles(text: str, n: int = 4) -> set[str]:
    words = _WORD.findall(text.casefold())
    if len(words) < n:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def _numbers(text: str) -> tuple[str, ...]:
    return tuple(sorted(_NUM.findall(text)))


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


_MASKS: dict[int, "np.ndarray"] = {}


def _minhash(shingles: set[str], n_perm: int) -> tuple[int, ...]:
    """MinHash signature.  Each shingle is hashed once (blake2b, 64 bit); the
    n_perm "permutations" are XORs with fixed random masks, vectorised."""
    if not shingles:
        return tuple([0] * n_perm)
    if n_perm not in _MASKS:
        _MASKS[n_perm] = np.random.default_rng(20261123).integers(
            0, np.iinfo(np.uint64).max, size=n_perm, dtype=np.uint64)
    base = np.fromiter(
        (int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big") for s in shingles),
        dtype=np.uint64, count=len(shingles))
    return tuple(int(v) for v in np.bitwise_xor.outer(_MASKS[n_perm], base).min(axis=1))


def near_duplicate_groups(
    texts: list[str], *, threshold: float = 0.85, n_perm: int = 32, bands: int = 8
) -> list[int]:
    """Group id per text; texts in the same group are near-duplicates.

    MinHash + LSH banding proposes candidate pairs; each candidate is then
    confirmed with exact Jaccard >= threshold and identical number multisets,
    so the result has no LSH false positives.  It can miss pairs: with 8 bands
    of 4 rows an ideal MinHash misses a Jaccard-0.85 pair about 0.3% of the time.
    """
    shingle_sets = [_shingles(t) for t in texts]
    numbers = [_numbers(t) for t in texts]
    parent = list(range(len(texts)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    rows = n_perm // bands
    buckets: dict[tuple[int, tuple[int, ...]], list[int]] = defaultdict(list)
    for i, sh in enumerate(shingle_sets):
        sig = _minhash(sh, n_perm)
        for b in range(bands):
            buckets[(b, sig[b * rows:(b + 1) * rows])].append(i)
    checked: set[tuple[int, int]] = set()
    for members in buckets.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                i, j = members[x], members[y]
                if (i, j) in checked or find(i) == find(j):
                    continue
                checked.add((i, j))
                if numbers[i] == numbers[j] and jaccard(shingle_sets[i], shingle_sets[j]) >= threshold:
                    parent[find(j)] = find(i)
    roots: dict[int, int] = {}
    return [roots.setdefault(find(i), len(roots)) for i in range(len(texts))]


def drop_exact_repeats(texts: list[str]) -> list[int]:
    """Indices to keep: first occurrence of each normalised text (one document)."""
    seen: set[str] = set()
    keep = []
    for i, t in enumerate(texts):
        h = text_hash(t)
        if h not in seen:
            seen.add(h)
            keep.append(i)
    return keep
