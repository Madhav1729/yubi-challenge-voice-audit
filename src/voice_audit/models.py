"""Core data contracts: what a call looks like going in, and what a verdict looks like coming out."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Severity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}


class Turn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    speaker: Literal["AGENT", "CUSTOMER"]
    text: str = Field(max_length=10_000)


class CallRecord(BaseModel):
    """One completed call, as delivered by the voice platform (post speech-to-text)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    call_id: str = Field(min_length=1, max_length=128)
    lender_id: str = Field(min_length=1, max_length=64)
    borrower_id: str = Field(min_length=1, max_length=128)
    call_type: Literal["collections"] = "collections"
    started_at: datetime
    duration_s: int = Field(ge=0, le=6 * 3600)
    turns: list[Turn] = Field(min_length=1, max_length=2_000)

    @field_validator("started_at")
    @classmethod
    def _must_be_timezone_aware(cls, v: datetime) -> datetime:
        # A naive timestamp makes calling-hour checks ambiguous -> reject rather than guess.
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("started_at must include a timezone offset")
        return v


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    severity: Severity
    turn_index: int | None  # None = call-level (metadata) finding
    evidence: str  # exact substring of the original turn text, or a metadata description
    detector: str
    confidence: float = Field(ge=0.0, le=1.0)
    needs_review: bool = False

    def sort_key(self) -> tuple:
        return (-self.severity.rank, self.rule_id, -1 if self.turn_index is None else self.turn_index, self.evidence)


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    call_id: str
    lender_id: str
    borrower_id: str
    status: Literal["PASS", "FLAG", "REVIEW"]
    policy_hash: str
    findings: list[Finding]


class QuarantineRecord(BaseModel):
    line_no: int | None
    call_id: str | None
    reason: str
