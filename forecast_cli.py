"""Compute the local Reliance vs NIFTY 50 forecast and chronological backtest."""

import json
import sys
from datetime import datetime
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from market_sources import BENCHMARK, EQUITY, IST, latest_expected_session


HORIZON = 20
MIN_TRAIN = 24
HOLDOUT = 12
METHOD = "20-session-smoothed-frequency-v1"
LOCAL_REPORT = Path(__file__).parent / ".promptwaves" / "reliance_forecast.json"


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


def main():
    from market_cli import fetch_history

    as_of = datetime.now(IST)
    try:
        equity = fetch_history(EQUITY.symbol, 10, period="5y")
        benchmark = fetch_history(BENCHMARK.symbol, 10, period="5y")
        report = build_forecast(equity, benchmark, as_of)
        save_local_report(report)
    except Exception as exc:
        print(f"Forecast unavailable. {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
