"""Compute local company forecasts against NIFTY 50 and backtest them."""

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from company_sources import COMPANIES, local_forecast_path
from market_sources import BENCHMARK, DAY, IST, REGULAR_CLOSE_READY, latest_expected_session


HORIZON = 20
MIN_TRAIN = 24
HOLDOUT = 12
METHOD = "20-session-smoothed-frequency-v1"
LOCAL_REPORT = local_forecast_path("RELIANCE")


def probability(wins, count):
    return (wins + 1) / (count + 2)


def build_forecast(equity, benchmark, as_of):
    expected = latest_expected_session(as_of)
    if expected is None:
        raise ValueError("The NSE calendar cannot verify the latest completed market session.")
    if expected not in equity or expected not in benchmark:
        raise ValueError("A closing price for the latest completed session is missing or stale.")

    # Include one-sided dates in the timeline so missing bars cannot shorten a window.
    sessions = sorted(day for day in equity.keys() | benchmark.keys() if day <= expected)
    shared = equity.keys() & benchmark.keys()
    windows = []
    skipped = 0
    for start in range(0, len(sessions) - HORIZON, HORIZON):
        end = start + HORIZON
        dates = sessions[start:end + 1]
        if not shared.issuperset(dates):
            skipped += 1
            continue
        origin, maturity = dates[0], dates[-1]
        # Comparing close ratios by cross-multiplying. A tie is not a win.
        won = equity[maturity] * benchmark[origin] > benchmark[maturity] * equity[origin]
        windows.append((origin, maturity, won))

    if len(windows) < MIN_TRAIN + HOLDOUT:
        raise ValueError(f"Need at least {MIN_TRAIN + HOLDOUT} complete historical windows; found {len(windows)}.")

    training = windows[:-HOLDOUT]
    held_out = windows[-HOLDOUT:]
    wins = sum(won for _, _, won in training)
    count = len(training)
    errors = []
    for _, _, won in held_out:
        # Contiguous windows share at most the endpoint, which is known at forecast time.
        estimate = probability(wins, count)
        errors.append((estimate - int(won)) ** 2)
        wins += won
        count += 1

    return {
        "method": METHOD,
        "as_of_ist": as_of.astimezone(IST).isoformat(timespec="seconds"),
        "session": expected.isoformat(),
        "history_start": sessions[0].isoformat(),
        "horizon_sessions": HORIZON,
        "probability": probability(wins, count),
        "historical_wins": wins,
        "historical_windows": count,
        "skipped_windows": skipped,
        "holdout": {
            "first_origin": held_out[0][0].isoformat(),
            "last_maturity": held_out[-1][1].isoformat(),
            "predictions": HOLDOUT,
            "brier_score": mean(errors),
            "neutral_brier_score": 0.25,
        },
    }


def save_local_report(report, path=LOCAL_REPORT):
    path.parent.mkdir(exist_ok=True)
    pending = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary_path = Path(pending.name)
    try:
        with pending:
            json.dump(report, pending, indent=2)
            pending.write("\n")
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def report_for_company(ticker, bars, benchmark, as_of, expected):
    equity = {day: close for day, (close, _) in bars.items()}
    session = max((day for day in equity.keys() & benchmark.keys() if day <= expected), default=None)
    if session is None:
        raise ValueError("The feeds have no shared completed closing date.")
    cutoff = as_of
    if session < expected:
        # Replay from the old close, with the actual retrieval time recorded separately.
        cutoff = datetime.combine(session, REGULAR_CLOSE_READY, tzinfo=IST)
        if latest_expected_session(cutoff) != session:
            raise ValueError("The older shared session is outside the verified calendar.")
    report = build_forecast(equity, benchmark, cutoff)
    close, volume = bars[session]
    report.update(ticker=ticker, close=close, volume=volume, retrieved_at_ist=as_of.isoformat(timespec="seconds"))
    return report


def main():
    from market_cli import fetch_daily_bars

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", choices=(*COMPANIES, "all"), default="RELIANCE")
    args = parser.parse_args()
    tickers = tuple(COMPANIES) if args.company == "all" else (args.company,)

    as_of = datetime.now(IST)
    expected = latest_expected_session(as_of)
    if expected is None:
        print("The NSE calendar cannot verify the latest completed market session.", file=sys.stderr)
        return 1
    span = {"start": expected.replace(year=expected.year - 5), "end": expected + DAY}
    try:
        benchmark = {
            day: close for day, (close, _) in fetch_daily_bars(BENCHMARK.symbol, 10, **span).items()
        }
    except Exception as exc:
        print(f"Benchmark unavailable. {exc}", file=sys.stderr)
        return 1
    reports = {}
    for ticker in tickers:
        try:
            bars = fetch_daily_bars(COMPANIES[ticker].instrument.symbol, 10, **span)
            report = report_for_company(ticker, bars, benchmark, as_of, expected)
            path = local_forecast_path(ticker)
            try:
                previous_session = date.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["session"])
            except (OSError, KeyError, TypeError, ValueError):
                previous_session = date.min
            session = date.fromisoformat(report["session"])
            if session >= previous_session:
                save_local_report(report, path)
            if session < expected:
                print(f"{ticker}: latest shared data is stale ({session}); expected {expected}.", file=sys.stderr)
            reports[ticker] = report
        except Exception as exc:
            print(f"{ticker} forecast unavailable. {exc}", file=sys.stderr)
    print(json.dumps(reports.get(args.company, reports), indent=2))
    return 0 if len(reports) == len(tickers) and all(r["session"] == expected.isoformat() for r in reports.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
