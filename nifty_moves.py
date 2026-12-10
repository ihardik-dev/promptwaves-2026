"""Verify recent NIFTY 50 moves from the app's Yahoo closing-price history."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from itertools import pairwise

from market_sources import BENCHMARK, IST, latest_expected_session
from reliance_shock import ReviewedClaim


SHARP_MOVE = Decimal("0.015")


@dataclass(frozen=True)
class NiftyMove:
    previous_day: date
    day: date
    change: Decimal

    @property
    def is_sharp(self):
        return abs(self.change) >= SHARP_MOVE

    def review(self):
        reason = (f"NIFTY 50 closed {self.change:+.2%} from {self.previous_day:%d %b %Y} "
                  f"to {self.day:%d %b %Y} using Yahoo Finance.")
        kind = "nifty_drop" if self.change < 0 else "nifty_rise"
        return ReviewedClaim(
            "NIFTY 50 closing move", "accepted" if self.is_sharp else "excluded", reason,
            BENCHMARK.source_url, self.day, kind if self.is_sharp else None, "Yahoo Finance · NIFTY 50 history",
        )


def nifty_moves(benchmark, through):
    """Compare adjacent positive Yahoo closes no later than the completed cutoff."""
    sessions = sorted(day for day in benchmark if day <= through)
    return tuple(
        NiftyMove(previous, day, (Decimal(str(benchmark[day])) - Decimal(str(benchmark[previous])))
                  / Decimal(str(benchmark[previous])))
        for previous, day in pairwise(sessions)
        if benchmark[previous] > 0 and benchmark[day] > 0
        and latest_expected_session(datetime.combine(day, time.min, tzinfo=IST)) in (None, previous)
    )
