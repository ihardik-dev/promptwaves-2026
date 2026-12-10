"""Fetch ticker-based company metrics from Yahoo Finance."""

from datetime import date
from math import isfinite
from numbers import Real

import yfinance


def finite_number(value):
    if isinstance(value, Real) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def fetch_snapshot(symbol):
    ticker = yfinance.Ticker(symbol)
    try:
        quote = ticker.get_info() or {}
    except Exception:
        # A provider failure must not hide prices or independently sourced fields.
        quote = {}

    keys = ("trailingPE", "bookValue", "marketCap", "fiftyTwoWeekHigh",
            "fiftyTwoWeekLow", "trailingAnnualDividendYield", "returnOnEquity")
    metrics = {key: finite_number(quote.get(key)) for key in keys}
    if quote.get("currency") != "INR":
        for key in ("marketCap", "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "bookValue"):
            metrics[key] = None
    elif quote.get("financialCurrency") not in (None, "INR"):
        metrics["bookValue"] = None
    return metrics


def fetch_roce(symbol, as_of: date):
    """Annual EBIT divided by year-end capital employed for the same period."""
    ticker = yfinance.Ticker(symbol)
    try:
        income = ticker.get_income_stmt()
        balance = ticker.get_balance_sheet()
    except Exception:
        return None

    if "EBIT" not in income.index or not {"TotalAssets", "CurrentLiabilities"} <= set(balance.index):
        return None
    periods = income.columns.intersection(balance.columns).dropna().sort_values(ascending=False)
    for period in periods:
        if period.date() > as_of:
            continue
        ebit = finite_number(income.at["EBIT", period])
        assets = finite_number(balance.at["TotalAssets", period])
        liabilities = finite_number(balance.at["CurrentLiabilities", period])
        if ebit is not None and assets is not None and liabilities is not None and assets > liabilities >= 0:
            return ebit / (assets - liabilities), period.date()
    return None
