"""Build and stress-test a long-only paper portfolio from a dated input snapshot."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_DOWN, Decimal
from fractions import Fraction
from itertools import accumulate
from math import sqrt
from operator import mul
from statistics import covariance, stdev, variance

from paper_portfolio import DRAWDOWN_LIMIT, PAISE, Candidate, Portfolio, Position, usable_number


PAPER_CAPITAL = Decimal("1000000.00")
MAX_POSITION = Decimal("0.15")
MAX_SECTOR = Decimal("0.30")
MIN_CASH = Decimal("0.10")
MIN_PROBABILITY = 0.52
MIN_SESSIONS = 60
MAX_SESSIONS = 90
VAR_HORIZON = 20
NORMAL_95_QUANTILE = 1.6448536269514722


@dataclass(frozen=True)
class RiskCandidate(Candidate):
    daily_returns: Mapping[date, float] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class Scenario:
    name: str
    loss_fraction: float  # Negative means a gain under the scenario.
    exceeds_drawdown_budget: bool


@dataclass(frozen=True)
class RiskSnapshot:
    portfolio: Portfolio
    session: date | None
    historical_drawdown_before: float
    historical_drawdown: float
    equity_scale: float
    scenarios: tuple[Scenario, ...]
    benchmark_returns: tuple[tuple[date, float], ...] = field(repr=False)
    market_beta: float = 0.0


def _valid_returns(returns):
    return all(usable_number(value) and value >= -1 for value in returns)


def _size_positions(capital, sectors, scores):
    """Grow active positions proportionally until a cap binds, then redistribute."""
    invested = Fraction(0)
    target = Fraction(capital * (1 - MIN_CASH))
    position_cap, sector_cap = Fraction(capital * MAX_POSITION), Fraction(capital * MAX_SECTOR)
    values = dict.fromkeys(scores, Fraction(0))
    sector_values = defaultdict(Fraction)
    active = dict(scores)
    while active and invested < target:
        sector_scores = defaultdict(Fraction)
        for ticker, score in active.items():
            sector_scores[sectors[ticker]] += score

        budget_step = (target - invested) / sum(active.values())
        position_steps = {ticker: (position_cap - values[ticker]) / score for ticker, score in active.items()}
        sector_steps = {
            sector: (sector_cap - sector_values[sector]) / score for sector, score in sector_scores.items()
        }
        step = min(budget_step, *position_steps.values(), *sector_steps.values())
        for ticker, score in active.items():
            increase = score * step
            values[ticker] += increase
            sector_values[sectors[ticker]] += increase
            invested += increase
        if step == budget_step:
            break
        active = {
            ticker: score for ticker, score in active.items()
            if position_steps[ticker] > step and sector_steps[sectors[ticker]] > step
        }
    notes = {}
    for ticker, value in values.items():
        if value == position_cap:
            notes[ticker] = "Reached the 15% company cap before any drawdown adjustment."
        elif sector_values[sectors[ticker]] == sector_cap:
            notes[ticker] = "The 30% sector cap limited the combined allocation to this sector."
        else:
            notes[ticker] = "Sized using forecast strength above 50% divided by historical volatility."
    return {ticker: Decimal(value // Fraction(PAISE)) * PAISE for ticker, value in values.items()}, notes


def _historical_drawdown(weights, paths, sessions):
    """Replay a buy-and-hold allocation from an initial NAV of one, with flat cash."""
    cash = 1 - sum(weights.values())
    peak = 1.0
    maximum = 0.0
    for index in range(sessions):
        equity = cash + sum(weight * paths[ticker][index] for ticker, weight in weights.items())
        peak = max(peak, equity)
        maximum = max(maximum, 1 - equity / peak)
    return maximum


def _drawdown_limit(values, capital, histories, sessions):
    paths = {
        ticker: tuple(accumulate((1 + change for change in changes), mul))
        for ticker, changes in histories.items()
    }

    def drawdown(allocations):
        weights = {ticker: float(value / capital) for ticker, value in allocations.items() if value}
        return _historical_drawdown(weights, paths, sessions)

    before = drawdown(values)
    limit = float(DRAWDOWN_LIMIT)
    if before <= limit:
        return values, before, before, 1.0

    # Recompute on the rounded holdings so the returned allocation also passes.
    lower, upper = Decimal(0), Decimal(1)
    accepted = dict.fromkeys(values, Decimal(0))
    after = 0.0
    for _ in range(40):
        scale = (lower + upper) / 2
        trial = {ticker: (value * scale).quantize(PAISE, rounding=ROUND_DOWN) for ticker, value in values.items()}
        measured = drawdown(trial)
        if measured <= limit:
            lower, accepted, after = scale, trial, measured
        else:
            upper = scale
    return accepted, before, after, float(lower)


def _sector_key(candidate):
    return " ".join(candidate.sector.casefold().split())


def _stress_scenarios(portfolio, histories, benchmark):
    weights = {}
    sector_values = defaultdict(Decimal)
    sector_labels = {}
    for position in portfolio.positions:
        if position.value:
            ticker = position.candidate.ticker
            sector = _sector_key(position.candidate)
            weights[ticker] = float(position.value / portfolio.capital)
            sector_values[sector] += position.value
            sector_labels.setdefault(sector, position.candidate.sector.strip())

    market_beta, sector_loss, spike_var = 0.0, 0.0, 0.0
    sector_name = "Top sector −15% (no equity holdings)"
    if weights:
        portfolio_returns = tuple(
            sum(weight * histories[ticker][index] for ticker, weight in weights.items())
            for index in range(len(benchmark))
        )
        market_beta = covariance(portfolio_returns, benchmark) / variance(benchmark)
        top_sector = min(sector_values, key=lambda sector: (-sector_values[sector], sector))
        sector_name = f"{sector_labels[top_sector]} −15%"
        sector_loss = float(Decimal("0.15") * sector_values[top_sector] / portfolio.capital)
        spike_var = 2 * stdev(portfolio_returns) * sqrt(VAR_HORIZON) * NORMAL_95_QUANTILE

    losses = (("NIFTY 50 −10%", 0.10 * market_beta), (sector_name, sector_loss),
              ("2× volatility (20-session 95% VaR)", spike_var))
    scenarios = tuple(
        Scenario(name, loss, loss > float(DRAWDOWN_LIMIT))
        for name, loss in losses
    )
    return scenarios, market_beta


def _evaluate_allocations(positions, capital, benchmark_returns):
    sessions = tuple(day for day, _ in benchmark_returns)
    benchmark = tuple(value for _, value in benchmark_returns)
    histories = {position.candidate.ticker: tuple(position.candidate.daily_returns[day] for day in sessions)
                 for position in positions if position.value}
    values = {position.candidate.ticker: position.value for position in positions}
    accepted, before, after, scale = _drawdown_limit(values, capital, histories, len(sessions))
    limited = tuple(
        replace(position, value=accepted[position.candidate.ticker],
                reason=f"{position.reason} Reduced to meet the 8% historical drawdown budget.")
        if accepted[position.candidate.ticker] < position.value else position
        for position in positions
    )
    portfolio = Portfolio(capital, capital - sum(accepted.values()), limited)
    scenarios, market_beta = _stress_scenarios(portfolio, histories, benchmark)
    return RiskSnapshot(portfolio, sessions[-1] if sessions else None, before, after, scale, scenarios,
                        benchmark_returns, market_beta)


def trim_risk_snapshot(snapshot: RiskSnapshot, reductions: Mapping[str, Decimal], reason: str) -> RiskSnapshot:
    """Move a fraction of each named holding into cash and recheck portfolio risk."""
    if any(not fraction.is_finite() or not 0 <= fraction <= 1 for fraction in reductions.values()):
        raise ValueError("A shock reduction must be a fraction between zero and one.")
    portfolio = snapshot.portfolio
    positions = []
    for position in portfolio.positions:
        fraction = reductions.get(position.candidate.ticker, Decimal(0))
        value = (position.value * (1 - fraction)).quantize(PAISE, rounding=ROUND_DOWN)
        positions.append(replace(position, value=value, reason=f"{position.reason} {reason} trimmed this holding.")
                         if value < position.value else position)
    if tuple(positions) == portfolio.positions:
        return snapshot
    return _evaluate_allocations(positions, portfolio.capital, snapshot.benchmark_returns)


def build_risk_snapshot(
    candidates: Sequence[RiskCandidate],
    benchmark_returns: Mapping[date, float],
    *,
    capital: Decimal = PAPER_CAPITAL,
) -> RiskSnapshot:
    """Size eligible forecasts using aligned simple daily returns through the snapshot date.

    Callers supply verified forecasts and benchmark session dates through their cutoff.
    Supply upstream freshness and source failures using each candidate's exclusion field.
    Missing risk inputs leave that position in cash.
    """
    if not capital.is_finite() or capital <= 0 or capital != capital.quantize(PAISE):
        raise ValueError("Paper capital must be positive and specified to the paise.")
    by_ticker = {candidate.ticker: candidate for candidate in candidates}
    if len(by_ticker) != len(candidates) or any(not ticker.strip() for ticker in by_ticker):
        raise ValueError("Paper portfolio tickers must be distinct and non-empty.")

    sessions = sorted(benchmark_returns)[-MAX_SESSIONS:]
    benchmark = tuple(benchmark_returns[day] for day in sessions)
    benchmark_variance = 0.0
    if len(benchmark) >= MIN_SESSIONS and _valid_returns(benchmark):
        benchmark_variance = variance(benchmark)

    scores, exclusions = {}, {}
    for ticker, candidate in by_ticker.items():
        probability = candidate.probability
        returns = tuple(candidate.daily_returns.get(day) for day in sessions)
        if candidate.exclusion:
            exclusions[ticker] = candidate.exclusion
        elif not candidate.sector.strip():
            exclusions[ticker] = "Sector unavailable"
        elif not usable_number(probability) or not 0 <= probability <= 1:
            exclusions[ticker] = "Forecast probability unavailable"
        elif probability <= MIN_PROBABILITY:
            exclusions[ticker] = "Forecast probability must exceed 52%"
        elif benchmark_variance <= 0:
            exclusions[ticker] = "Benchmark risk history unavailable"
        elif not _valid_returns(returns):
            exclusions[ticker] = "Incomplete or invalid returns for the benchmark sessions"
        else:
            volatility = stdev(returns)
            if volatility == 0:
                exclusions[ticker] = "Historical volatility is zero"
                continue
            scores[ticker] = (Fraction(str(probability)) - Fraction("0.50")) / Fraction(str(volatility))

    sectors = {ticker: _sector_key(candidate) for ticker, candidate in by_ticker.items()}
    values, notes = _size_positions(capital, sectors, scores)
    positions = []
    for ticker, candidate in sorted(by_ticker.items()):
        value = values.get(ticker, Decimal(0))
        reason = exclusions[ticker] if ticker in exclusions else f"{candidate.probability:.1%} forecast cleared 52%. {notes[ticker]}"
        if ticker in values and not value:
            reason = "Allocation below one paise"
        positions.append(Position(candidate, value, reason))

    return _evaluate_allocations(positions, capital, tuple(zip(sessions, benchmark)))
