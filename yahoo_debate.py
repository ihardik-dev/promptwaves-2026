"""Build explicitly labeled, ticker-specific Yahoo Finance debate evidence."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from math import sqrt
from statistics import stdev
from urllib.parse import quote

from filing_research import FinancialObservation, Finding
from market_sources import BENCHMARK, IST
from nse_debate import DebateFinding, DebatePacket
from nse_discovery import Filing


def decimal_value(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def quarterly_findings(symbol, name, now):
    import yfinance

    ticker = yfinance.Ticker(f"{symbol}.NS")
    try:
        statement = ticker.get_income_stmt(freq="quarterly")
    except Exception:
        return ()
    if statement is None or statement.empty:
        return ()

    keys = {
        "Total Revenue": ("Total Revenue", "Revenue"),
        "Net income": ("Net Income", "Net Income Common Stockholders", "Net Income Including Noncontrolling Interests"),
    }
    actual = {str(index).casefold(): index for index in statement.index}
    periods = sorted((column for column in statement.columns if column.date() <= now.date()), reverse=True)
    if len(periods) < 2:
        return ()

    source_url = f"https://finance.yahoo.com/quote/{quote(symbol + '.NS')}/financials/"
    publication = datetime.now(IST)
    filing = Filing(publication, "Yahoo Finance quarterly financials", source_url, False)
    results = []
    for label, candidates in keys.items():
        row = next((actual[candidate.casefold()] for candidate in candidates if candidate.casefold() in actual), None)
        if row is None:
            continue
        values = [(period, decimal_value(statement.at[row, period])) for period in periods]
        values = [(period, value) for period, value in values if value is not None]
        if len(values) < 2:
            continue
        (latest_day, latest), (prior_day, prior) = values[:2]
        if latest_day.date() == prior_day.date():
            continue
        observations = tuple(
            FinancialObservation(amount, str(amount), "reported currency units (Yahoo Finance)",
                                 "Quarter ended", period.date(), "unspecified")
            for period, amount in ((latest_day, latest), (prior_day, prior))
        )
        passage = None
        finding = Finding(
            f"yahoo:{symbol}:{label.casefold().replace(' ', '-')}",
            f"{label} — latest reported quarter compared with the preceding reported quarter.",
            f"Yahoo Finance · {symbol}.NS quarterly financials · {label} row · "
            f"{latest_day.date():%d %b %Y} vs {prior_day.date():%d %b %Y}",
            source_url,
            passage,
            observations,
        )
        results.append(DebateFinding(filing, finding))
    return tuple(results)


def market_findings(symbol, now, load_bars):
    expected = now.astimezone(IST).date()
    equity = load_bars(f"{symbol}.NS", expected)
    benchmark = load_bars(BENCHMARK.symbol, expected)
    dates = sorted(equity.keys() & benchmark.keys())
    if len(dates) < 61:
        return ()
    dates = dates[-61:]
    daily = [equity[day][0] / equity[previous][0] - 1 for previous, day in zip(dates, dates[1:])]
    benchmark_return = benchmark[dates[-1]][0] / benchmark[dates[0]][0] - 1
    equity_return = equity[dates[-1]][0] / equity[dates[0]][0] - 1
    relative = equity_return - benchmark_return
    volatility = stdev(daily) * sqrt(252)
    source_url = f"https://finance.yahoo.com/quote/{quote(symbol + '.NS')}/history/"
    filing = Filing(datetime.now(IST), "Yahoo Finance price history", source_url, False)
    rows = (
        ("60-session return vs NIFTY 50", relative * 100, "percentage points",
         f"{equity_return:.2%} share return less {benchmark_return:.2%} NIFTY 50 return"),
        ("60-session annualized volatility", volatility * 100, "percent",
         "Annualized standard deviation of 60 daily share returns"),
    )
    findings = []
    for index, (label, number, unit, detail) in enumerate(rows):
        amount = Decimal(str(round(number, 4)))
        observation = FinancialObservation(amount, str(amount), unit, "60 NSE sessions",
                                           dates[-1], "market data")
        finding = Finding(
            f"yahoo:{symbol}:market:{index}",
            f"{label}: {detail}.",
            f"Yahoo Finance · {symbol}.NS and NIFTY 50 daily closes · "
            f"{dates[0]:%d %b %Y} to {dates[-1]:%d %b %Y}",
            source_url,
            None,
            (observation,),
        )
        findings.append(DebateFinding(filing, finding))
    return tuple(findings)


def fallback_packet(packet, listing, now, load_bars):
    """Use Yahoo only when NSE selection did not produce two distinct findings."""
    if len(packet.entries) >= 2:
        return packet, False
    entries = list(quarterly_findings(listing.symbol, listing.name, now))
    if len(entries) < 2:
        try:
            market = market_findings(listing.symbol, now, load_bars)
        except Exception:
            market = ()
        entries.extend(market)
    distinct = {entry.finding.id: entry for entry in entries}
    if len(distinct) < 2:
        return packet, False
    return replace(
        packet,
        entries=tuple(distinct.values()),
        baseline=distinct[next(iter(distinct))].filing,
        updates=(),
        limitations=(*packet.limitations, "NSE filings yielded fewer than two findings. Debate evidence comes from dated Yahoo Finance financial or price data."),
    ), True
