"""Long-only paper allocation and one-period stress tests for the watchlist."""

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from math import isfinite

from company_sources import COMPANIES, local_forecast_path
from forecast_cli import HORIZON, METHOD
from market_sources import latest_expected_session, session_freshness


STARTING_CASH = Decimal("100000.00")
POSITION_LIMIT = Decimal("0.10")
SECTOR_LIMIT = Decimal("0.25")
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


@dataclass(frozen=True)
class StressResult:
    ending_equity: Decimal
    drawdown: Decimal
    paused: bool
    changes: tuple[tuple[Position, Decimal], ...]


def usable_number(value):
    return type(value) in (int, float) and isfinite(value)


def read_candidates(now, *, read_path=local_forecast_path):
    expected = latest_expected_session(now)
    candidates = []
    for ticker, company in COMPANIES.items():
        probability = None
        try:
            report = json.loads(read_path(ticker).read_text(encoding="utf-8"))
            session = date.fromisoformat(report["session"])
            generated = datetime.fromisoformat(report["as_of_ist"])
            value = report["probability"]
            close = report.get("close")
        except FileNotFoundError:
            reason = "Forecast unavailable"
        except (OSError, TypeError, ValueError, KeyError):
            reason = "Forecast could not be read"
        else:
            freshness = session_freshness(session, expected)
            if freshness == "stale":
                reason = f"Stale close from {session:%d %b %Y}"
            elif freshness != "latest_expected_close":
                reason = "Closing session could not be verified"
            elif (
                generated.tzinfo is None or generated > now
                or report.get("ticker") != ticker or report.get("method") != METHOD
                or report.get("horizon_sessions") != HORIZON
                or not usable_number(value) or not 0 <= value <= 1
            ):
                reason = "Current forecast could not be verified"
            elif not usable_number(close) or close <= 0:
                reason = "Closing price unavailable"
            else:
                probability, reason = value, ""
        candidates.append(Candidate(ticker, company.sector, probability, reason))
    return tuple(candidates)


def allocate(candidates, *, capital=STARTING_CASH, paused=False):
    """Rank verified estimates above neutral and size each within both caps."""
    cash = capital
    sector_values = {}
    positions = []
    ordered = sorted(candidates, key=lambda candidate: (-(candidate.probability or 0), candidate.ticker))
    for candidate in ordered:
        value = Decimal(0)
        if paused:
            reason = "Drawdown pause · no new position"
        elif candidate.exclusion:
            reason = candidate.exclusion
        elif candidate.probability is None or candidate.probability <= 0.5:
            reason = "Estimate does not exceed 50%"
        else:
            sector_value = sector_values.get(candidate.sector, Decimal(0))
            company_room = capital * POSITION_LIMIT
            sector_room = capital * SECTOR_LIMIT - sector_value
            value = min(company_room, sector_room, cash).quantize(PAISE, rounding="ROUND_DOWN")
            if cash <= min(company_room, sector_room):
                reason = "Available cash limit"
            elif sector_room < company_room:
                reason = "Sector limit reached" if value == 0 else "Limited by the sector cap"
            else:
                reason = "Sized at the company cap"
            sector_values[candidate.sector] = sector_value + value
            cash -= value
        positions.append(Position(candidate, value, reason))
    return Portfolio(capital, cash, tuple(positions))


def stress(portfolio, decline_pct, *, sector=None):
    """Apply a hypothetical selloff with zero return on cash."""
    if not 0 <= decline_pct <= 100:
        raise ValueError("The decline must be between 0% and 100%.")
    decline = Decimal(decline_pct) / 100
    changes = tuple(
        (position, -(position.value * decline).quantize(PAISE))
        for position in portfolio.positions
        if position.value and (sector is None or position.candidate.sector == sector)
    )
    loss = -sum((change for _, change in changes), Decimal(0))
    ending = portfolio.capital - loss
    drawdown = loss / portfolio.capital if portfolio.capital else Decimal(0)
    return StressResult(ending, drawdown, drawdown >= DRAWDOWN_LIMIT, changes)


def sample_candidates():
    sample = {"RELIANCE": 0.62, "HDFCBANK": 0.60, "TCS": 0.57}
    return tuple(Candidate(ticker, COMPANIES[ticker].sector, estimate) for ticker, estimate in sample.items())
