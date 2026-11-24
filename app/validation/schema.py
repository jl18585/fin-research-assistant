"""Structured answer format shared by both orchestrations and the validator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Status = Literal["answered", "abstained", "failed"]


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1)
    citations: list[str] = Field(default_factory=list)
    quote: str = ""


class CalcInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    value: float | int | str
    unit: str | None = None
    chunk_id: str | None = None


class Calculation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    formula: str | None = None
    expression: str | None = None
    inputs: list[CalcInput]
    params: dict[str, float | int | str] = Field(default_factory=dict)
    result: float | int | str
    unit: str | None = None
    label: str | None = None        # what was computed, in the model's words (V2)
    display: str | None = None      # the result as the program printed it: "34.64%", "$9,068 million"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = ""
    claims: list[Claim] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    status: Status = "answered"
    abstain_reason: str | None = None


@dataclass(frozen=True)
class ChunkRecord:
    """What the validator needs to know about a chunk."""

    chunk_id: str
    text: str
    chunk_type: str = "text"              # "text" | "table"
    ticker: str = ""
    company: str = ""
    fiscal_year: int | None = None
    fiscal_period: str | None = None      # "FY", "Q1".."Q4"
    form_type: str | None = None
    report_date: str | None = None        # ISO date


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    claim_index: int | None = None
    calc_index: int | None = None


@dataclass
class ValidationResult:
    status: Status
    answer: str
    claims: list[dict[str, Any]] = field(default_factory=list)       # surviving claims
    calculations: list[dict[str, Any]] = field(default_factory=list)  # verified calcs
    issues: list[Issue] = field(default_factory=list)
    dropped_claims: list[int] = field(default_factory=list)
    answer_rewritten: bool = False
    abstain_reason: str | None = None

    @property
    def issue_codes(self) -> set[str]:
        return {i.code for i in self.issues}
