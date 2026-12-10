"""Estimate 20-session relative performance after verified market events."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date

from forecast_cli import HORIZON
from nifty_moves import nifty_moves


RBI_2022_23 = "https://www.rbi.org.in/Scripts/AnnualReportPublications.aspx?Id=1384"
# Announcement dates from the RBI chronology and subsequent MPC resolutions.
RBI_HIKES = {
    date(2022, 5, 4): RBI_2022_23,
    date(2022, 6, 8): RBI_2022_23,
    date(2022, 8, 5): RBI_2022_23,
    date(2022, 9, 30): RBI_2022_23,
    date(2022, 12, 7): RBI_2022_23,
    date(2023, 2, 8): RBI_2022_23,
    date(2026, 10, 7): "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=63839",
    date(2026, 12, 4): "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116",
}
MIN_SHOCK_WINDOWS = 4
BASELINE_WEIGHT = 4


@dataclass(frozen=True)
class ShockForecast:
    probability: float | None
    events: tuple[date, ...] = ()
    wins: int = 0
    lag: int = 0
    unavailable: str = ""


def latest_verified_hike(current, outcomes):
    """Keep the latest verified RBI event for this browser session."""
    return max(
        (claim for claim in outcomes
         if claim.status == "accepted" and claim.kind == "repo_hike" and claim.day and claim.source_url
         and (current is None or claim.day > current.day)),
        key=lambda claim: claim.day, default=current,
    )


def forecast_after_hike(bars, benchmark, session, event_day, baseline):
    return _forecast_after_events(bars, benchmark, session, event_day, baseline, RBI_HIKES, "hike")


def forecast_after_move(bars, benchmark, session, move, baseline):
    event_days = (event.day for event in nifty_moves(benchmark, move.day) if event.is_sharp
                  and (event.change > 0) == (move.change > 0))
    return _forecast_after_events(bars, benchmark, session, move.day, baseline, event_days, "market move")


def _forecast_after_events(bars, benchmark, session, event_day, baseline, event_days, label):
    if event_day > session:
        return ShockForecast(None, unavailable=f"Wait for a completed NSE close on or after the {label}.")

    shared = bars.keys() & benchmark.keys()
    if session not in shared:
        return ShockForecast(None, unavailable="Company and benchmark closes are needed on the forecast date.")
    sessions = sorted(day for day in bars.keys() | benchmark.keys() if day <= session)
    # Use the first close on or after each event, then match the current elapsed sessions.
    lag = len(sessions) - 1 - bisect_left(sessions, event_day)
    if lag >= HORIZON:
        return ShockForecast(None, unavailable=f"The {label} is outside the {HORIZON}-session scenario window.")

    events = []
    wins = 0
    last_end = -1
    for day in sorted(event_days):
        if day < sessions[0] or day >= event_day:
            continue
        first = bisect_left(sessions, day)
        start = first + lag
        end = start + HORIZON
        if start < last_end or end >= len(sessions) or sessions[end] >= event_day:
            continue
        if not shared.issuperset(sessions[first:end + 1]):
            continue
        origin, maturity = sessions[start], sessions[end]
        wins += bars[maturity][0] * benchmark[origin] > benchmark[maturity] * bars[origin][0]
        events.append(day)
        last_end = end

    count = len(events)
    if count < MIN_SHOCK_WINDOWS:
        return ShockForecast(None, tuple(events), wins, lag,
                             f"Found {count} complete comparable {label} windows. At least {MIN_SHOCK_WINDOWS} are needed.")
    estimate = (wins + BASELINE_WEIGHT * baseline) / (count + BASELINE_WEIGHT)
    return ShockForecast(estimate, tuple(events), wins, lag)
