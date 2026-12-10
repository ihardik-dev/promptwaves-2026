"""Shared paper portfolio types and risk constants."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite



DRAWDOWN_LIMIT = Decimal("0.08")
PAISE = Decimal("0.01")


@dataclass(frozen=True)
class Candidate:
    ticker: str
    sector: str
    probability: float | None = None
    exclusion: str = ""


@dataclass(frozen=True)
class Position:
    candidate: Candidate
    value: Decimal
    reason: str


@dataclass(frozen=True)
class Portfolio:
    capital: Decimal
    cash: Decimal
    positions: tuple[Position, ...]


def usable_number(value):
    return type(value) in (int, float) and isfinite(value)
