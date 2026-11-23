"""Mutation check: corrupt one number in an otherwise valid answer and see
whether the validator still returns the corrupted number.

Hand-written bad answers only cover the cases someone thought of; this
measures the escape rate over systematic single-number corruptions.  Escapes
are expected when the corrupted value happens to equal another number in the
cited chunk — "appears in the cited chunk" is a necessary check, not proof of
support — so the test asserts a floor and prints the measured rate.
"""

import copy
import json
import random
import re

from app.tools.numparse import extract_numbers
from app.validation import numbers as num
from app.validation.validator import validate_answer
from tests.conftest import CHUNKS
from tests.test_validation import GOOD_ANSWERS, Q_REV

SWAP = {"million": "billion", "billion": "million"}


def _mutations(raw_number: str, rng: random.Random) -> list[str]:
    out = []
    digits = [i for i, ch in enumerate(raw_number) if ch.isdigit()]
    i = rng.choice(digits)                                   # change one digit
    new = rng.choice([d for d in "123456789" if d != raw_number[i]])
    out.append(raw_number[:i] + new + raw_number[i + 1:])
    m = re.search(r"million|billion", raw_number)            # change the scale word
    if m:
        out.append(raw_number.replace(m.group(0), SWAP[m.group(0)]))
    if "." in raw_number:                                    # move the decimal point
        out.append(raw_number.replace(".", "", 1))
    return out


def run_mutations(seed: int = 0) -> tuple[int, int, list[str]]:
    rng = random.Random(seed)
    total, escaped, escapes = 0, 0, []
    for name, raw in GOOD_ANSWERS.items():
        for ci, cl in enumerate(raw["claims"]):
            for n in num.answer_numbers(cl["text"]):
                if num.is_year(n):
                    continue
                for mutated in _mutations(n.raw, rng):
                    bad = copy.deepcopy(raw)
                    bad["claims"][ci]["text"] = cl["text"].replace(n.raw, mutated, 1)
                    bad["answer"] = raw["answer"].replace(n.raw, mutated, 1)
                    res = validate_answer(bad, CHUNKS.get, question=Q_REV)
                    total += 1
                    if res.status == "answered" and mutated in res.answer:
                        escaped += 1
                        escapes.append(f"{name}: {n.raw!r} -> {mutated!r}")
    return total, escaped, escapes


def test_single_number_corruptions_are_caught(capsys):
    total = escaped = 0
    escapes: list[str] = []
    for seed in range(20):
        t, e, es = run_mutations(seed)
        total, escaped, escapes = total + t, escaped + e, escapes + es
    rate = escaped / total
    with capsys.disabled():
        print(f"\n[mutation] corruptions={total} escaped={escaped} escape_rate={rate:.2%}")
        for line in sorted(set(escapes)):
            print(f"[mutation] escaped: {line}")
    assert total > 300
    assert rate <= 0.05
