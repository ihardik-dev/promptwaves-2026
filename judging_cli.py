"""Lock current local forecasts and score them with later judge-supplied outcomes."""

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from company_sources import COMPANIES, MACRO, local_forecast_path
from forecast_cli import HORIZON, METHOD
from market_sources import BENCHMARK, IST, REGULAR_CLOSE_READY, latest_expected_session


LOCKS = local_forecast_path("RELIANCE").parent / "judging"
MIN_DAYS = 28
MAX_DAYS = 56


def freeze_reports(tickers, as_of, *, read_path=local_forecast_path, storage=LOCKS):
    as_of = as_of.astimezone(IST)
    session = latest_expected_session(as_of)
    if session is None:
        raise ValueError("Cannot lock forecasts without a verified completed session.")
    predictions = {}
    for ticker in tickers:
        report = json.loads(read_path(ticker).read_text(encoding="utf-8"))
        probability = report["probability"]
        generated = datetime.fromisoformat(report["as_of_ist"])
        if (
            generated.tzinfo is None or generated > as_of or report.get("ticker") != ticker
            or report["session"] != session.isoformat() or report["method"] != METHOD
            or report["horizon_sessions"] != HORIZON or not 0 <= probability <= 1
        ):
            raise ValueError(f"Refresh the current {ticker} forecast before locking it.")
        documents = (*COMPANIES[ticker].evidence, *MACRO)
        predictions[ticker] = {
            "probability": probability,
            "sources": [item.url for item in documents if item.visible(generated)],
        }
    locked = {
        "locked_at_ist": as_of.isoformat(timespec="seconds"),
        "method": METHOD,
        "session": session.isoformat(),
        "benchmark": BENCHMARK.symbol,
        "horizon_sessions": HORIZON,
        "predictions": predictions,
    }
    storage.mkdir(parents=True, exist_ok=True)
    path = storage / f"{session.isoformat()}.json"
    # Publish the whole record atomically without overwriting an existing lock.
    pending = NamedTemporaryFile(mode="w", encoding="utf-8", dir=storage, delete=False)
    temporary = Path(pending.name)
    try:
        with pending:
            json.dump(locked, pending, indent=2)
            pending.write("\n")
        path.hardlink_to(temporary)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def score(locked, revealed, as_of):
    for field in ("session", "benchmark", "horizon_sessions"):
        if locked[field] != revealed[field]:
            raise ValueError(f"Revealed outcomes do not match the locked {field}.")
    origin = date.fromisoformat(locked["session"])
    maturity = date.fromisoformat(revealed["maturity_session"])
    as_of = as_of.astimezone(IST)
    if not origin + timedelta(days=MIN_DAYS) <= maturity <= origin + timedelta(days=MAX_DAYS):
        raise ValueError("The revealed maturity must fall 4–8 weeks after the forecast session.")
    if maturity > as_of.date() or (maturity == as_of.date() and as_of.time() < REGULAR_CLOSE_READY):
        raise ValueError("Outcomes remain pending until the maturity session has closed.")
    outcomes = revealed["outcomes"]
    predictions = locked["predictions"]
    if outcomes.keys() != predictions.keys() or any(type(value) is not bool for value in outcomes.values()):
        raise ValueError("Supply one true or false outperformance outcome for each locked company.")
    scores = {ticker: (record["probability"] - int(outcomes[ticker])) ** 2 for ticker, record in predictions.items()}
    return {"session": locked["session"], "maturity_session": maturity.isoformat(),
            "brier_by_company": scores, "mean_brier": mean(scores.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_subparsers(dest="action", required=True)
    action.add_parser("lock", help="Freeze the current local watchlist forecast once per session.")
    reveal = action.add_parser("score", help="Score a lock against judge-supplied outcomes after maturity.")
    reveal.add_argument("lock", type=Path)
    reveal.add_argument("revealed", type=Path)
    args = parser.parse_args()
    now = datetime.now(IST)
    try:
        if args.action == "lock":
            print(f"Forecasts locked at {freeze_reports(tuple(COMPANIES), now)}")
        else:
            locked = json.loads(args.lock.read_text(encoding="utf-8-sig"))
            revealed = json.loads(args.revealed.read_text(encoding="utf-8-sig"))
            print(json.dumps(score(locked, revealed, now), indent=2))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
