"""Parsing of numbers as they appear in financial reports and in answers.

Handles the error sources that dominate numeric financial QA:
thousands separators, parenthesised negatives, scale words (thousand /
million / billion), percent signs and currency symbols.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

SCALE_WORDS: dict[str, Decimal] = {
    "thousand": Decimal(10) ** 3,
    "thousands": Decimal(10) ** 3,
    "k": Decimal(10) ** 3,
    "million": Decimal(10) ** 6,
    "millions": Decimal(10) ** 6,
    "mn": Decimal(10) ** 6,
    "mm": Decimal(10) ** 6,
    "m": Decimal(10) ** 6,
    "billion": Decimal(10) ** 9,
    "billions": Decimal(10) ** 9,
    "bn": Decimal(10) ** 9,
    "b": Decimal(10) ** 9,
    "trillion": Decimal(10) ** 12,
    "trillions": Decimal(10) ** 12,
    "tn": Decimal(10) ** 12,
}

# Single-letter / short suffixes are only accepted when glued to the digits
# ("$1.2B", "350k"); spelled-out words may be separated by a space.
_ATTACHED_SUFFIX = r"(?:bn|mn|mm|tn|[kmb])(?![A-Za-z])"
_SPACED_WORD = r"(?:thousands?|millions?|billions?|trillions?)(?![A-Za-z])"

_MINUS = "-−–"  # hyphen-minus, unicode minus, en dash

NUMBER_RE = re.compile(
    rf"""
    (?<![A-Za-z0-9.,])                         # not inside a word/number
    (?P<open>\()?\s*
    (?P<sign>[{_MINUS}])?\s*
    (?P<cur1>[$€£¥])?\s*
    (?P<sign2>[{_MINUS}])?
    (?P<digits>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
    (?:
        (?P<suffix>{_ATTACHED_SUFFIX})
      | \s?(?P<pct>%|percent(?![A-Za-z])|percentage\ points?)
      | \s(?P<word>{_SPACED_WORD})
    )?
    (?P<close>\))?
    """,
    re.VERBOSE | re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedNumber:
    """A number as written.

    mantissa: the signed value of the digits as written (no scale applied).
    scale:    multiplier implied by a scale word/suffix (1 if none).
    decimals: number of digits written after the decimal point.
    """

    raw: str
    mantissa: Decimal
    scale: Decimal
    decimals: int
    is_percent: bool
    has_currency: bool
    start: int = 0
    end: int = 0

    @property
    def value(self) -> Decimal:
        """Value in base units (scale applied, percent NOT divided by 100)."""
        return self.mantissa * self.scale

    @property
    def has_scale(self) -> bool:
        return self.scale != 1

    @property
    def significant_digits(self) -> int:
        """Digits as written, ignoring leading zeros ("0.05" -> 1, "5,000" -> 4)."""
        digits = "".join(map(str, self.mantissa.as_tuple().digits)).lstrip("0")
        return len(digits) or 1


def _from_match(m: re.Match[str]) -> ParsedNumber | None:
    digits = m.group("digits")
    try:
        mantissa = Decimal(digits.replace(",", ""))
    except InvalidOperation:  # pragma: no cover - regex guarantees digits
        return None
    decimals = len(digits.split(".")[1]) if "." in digits else 0
    negative = bool(m.group("sign") or m.group("sign2"))
    # Parenthesised negative: "(1,234)" — both parens must belong to the number.
    if m.group("open") and m.group("close"):
        negative = True
    if negative:
        mantissa = -mantissa
    scale_token = (m.group("suffix") or m.group("word") or "").lower()
    scale = SCALE_WORDS.get(scale_token, Decimal(1))
    start, end = m.span("digits")
    return ParsedNumber(
        raw=m.group(0).strip(),
        mantissa=mantissa,
        scale=scale,
        decimals=decimals,
        is_percent=bool(m.group("pct")),
        has_currency=bool(m.group("cur1")),
        start=start,
        end=end,
    )


def extract_numbers(text: str) -> list[ParsedNumber]:
    """All numbers in `text`, in order of appearance."""
    out: list[ParsedNumber] = []
    for m in NUMBER_RE.finditer(text):
        n = _from_match(m)
        if n is not None:
            out.append(n)
    return out


def parse_number(text: str) -> ParsedNumber:
    """Parse a string that should contain exactly one number (a table cell,
    a tool argument).  Raises ValueError otherwise.

    Blank-cell markers used in financial tables ("—", "-", "") are rejected
    rather than read as zero: a missing value must not silently become 0.
    """
    stripped = text.strip()
    if stripped in {"", "-", "—", "–", "−", "n/a", "N/A", "NM", "nm"}:
        raise ValueError(f"not a number (blank cell marker): {text!r}")
    found = extract_numbers(stripped)
    if len(found) != 1:
        raise ValueError(f"expected exactly one number in {text!r}, found {len(found)}")
    n = found[0]
    # Anything left over other than currency/sign/paren/space means junk.
    leftover = NUMBER_RE.sub("", stripped).strip()
    if leftover and leftover not in {"(", ")", "$"}:
        raise ValueError(f"unexpected text around number in {text!r}: {leftover!r}")
    return n
