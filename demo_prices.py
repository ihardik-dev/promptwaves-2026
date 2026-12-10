"""Deterministic simulated prices for the hosted analytics demo."""

from datetime import datetime, timedelta
from functools import lru_cache
from math import exp
from random import Random

from market_sources import BENCHMARK, IST


DEMO_AS_OF = datetime(2026, 12, 9, 17, tzinfo=IST)


@lru_cache(maxsize=4)
def market_path(end):
    days = [end - timedelta(days=offset) for offset in reversed(range(1_120))]
    market = Random("promptwaves-demo-market")
    return tuple((day, market.gauss(0.0002, 0.011)) for day in days if day.weekday() < 5)


def demo_bars(symbol, end):
    equity = Random(f"promptwaves-demo:{symbol}")
    drift = equity.uniform(-0.001, 0.0015)
    beta = equity.uniform(0.7, 1.3)
    price = 100.0
    bars = {}
    for day, market_return in market_path(end):
        change = market_return if symbol == BENCHMARK.symbol else (
            beta * market_return + equity.gauss(drift, 0.012)
        )
        price *= exp(change)
        bars[day] = (price, None)
    return bars
