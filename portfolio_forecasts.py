"""Feed a single completed NSE session into the paper portfolio risk engine."""

from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

from company_sources import COMPANIES
from forecast_cli import report_for_company
from market_sources import BENCHMARK, latest_expected_session
from portfolio_risk import MAX_SESSIONS, MIN_SESSIONS, RiskCandidate, build_risk_snapshot


# Broad paper-risk groupings for the default universe.
PORTFOLIO_UNIVERSE = {
    "RELIANCE": "Diversified",
    **dict.fromkeys(("ONGC", "IOC", "BPCL"), "Energy"),
    **dict.fromkeys(("HDFCBANK", "ICICIBANK", "SBIN", "BANKBARODA", "KOTAKBANK"), "Banking"),
    **dict.fromkeys(("TCS", "INFY", "HCLTECH", "WIPRO"), "IT services"),
    "INDUSTOWER": "Telecom",
    **dict.fromkeys(("HINDUNILVR", "ITC", "NESTLEIND"), "Consumer staples"),
    **dict.fromkeys(("HEROMOTOCO", "M&M", "EICHERMOT"), "Automotive"),
    **dict.fromkeys(("LUPIN", "DRREDDY", "TORNTPHARM"), "Pharma"),
    "LT": "Engineering and construction",
    "AMBUJACEM": "Cement",
}


def _daily_returns(bars, sessions):
    # Use the benchmark's adjacent closing dates. A missing close invalidates both
    # surrounding returns, so a two-session price move cannot pass as a daily move.
    return {end: bars[end][0] / bars[start][0] - 1
            for start, end in pairwise(sessions) if start in bars and end in bars}


def build_forecast_portfolio(as_of, *, load_bars, universe=PORTFOLIO_UNIVERSE):
    """Use one Yahoo benchmark and up to four concurrent equity history requests."""
    expected = latest_expected_session(as_of)
    if expected is None:
        raise ValueError("The NSE calendar cannot verify the latest completed session.")
    benchmark_bars = load_bars(BENCHMARK.symbol, expected)
    benchmark = {day: close for day, (close, _) in benchmark_bars.items() if day <= expected}
    if expected not in benchmark:
        raise ValueError(f"Yahoo Finance has no NIFTY 50 close on {expected:%d %b %Y}.")
    sessions = sorted(benchmark)[-(MAX_SESSIONS + 1):]
    if len(sessions) <= MIN_SESSIONS:
        raise ValueError(f"Yahoo Finance supplied fewer than {MIN_SESSIONS} daily NIFTY 50 returns.")

    def load_candidate(entry):
        ticker, sector = entry
        company = COMPANIES.get(ticker)
        symbol = company.instrument.symbol if company else f"{ticker}.NS"
        try:
            bars = load_bars(symbol, expected)
            if expected not in bars:
                raise ValueError(f"Yahoo Finance has no close for {symbol} on {expected:%d %b %Y}.")
            report = report_for_company(ticker, bars, benchmark, as_of, expected)
        except (OSError, ValueError) as error:
            return RiskCandidate(ticker, sector, exclusion=str(error))
        return RiskCandidate(ticker, sector, report["probability"], daily_returns=_daily_returns(bars, sessions))

    with ThreadPoolExecutor(max_workers=4) as pool:
        candidates = tuple(pool.map(load_candidate, universe.items()))
    return build_risk_snapshot(candidates, _daily_returns(benchmark_bars, sessions))
