"""Apply explicit paper-risk rules to claims accepted by the shock verifier."""

from dataclasses import dataclass
from decimal import Decimal

from portfolio_risk import RiskSnapshot, trim_risk_snapshot
from reliance_shock import ReviewedClaim


@dataclass(frozen=True)
class ShockRule:
    label: str
    reduction: Decimal
    ticker: str | None = None


RULES = {
    "repo_hike": ShockRule("RBI repo-rate hike", Decimal("0.20")),
    "gst_penalty": ShockRule("Reliance GST dispute", Decimal("0.25"), "RELIANCE"),
    "nifty_drop": ShockRule("Sharp NIFTY 50 drop", Decimal("0.10")),
}


@dataclass(frozen=True)
class ShockBook:
    snapshot: RiskSnapshot
    events: tuple[ReviewedClaim, ...] = ()


@dataclass(frozen=True)
class PortfolioShock:
    before: RiskSnapshot
    after: ShockBook
    new_events: tuple[ReviewedClaim, ...]
    message: str


def apply_portfolio_shock(book, outcomes) -> PortfolioShock:
    """Consume only verified event metadata. The pasted text cannot set a trade or weight."""
    seen = {(event.kind, event.day) for event in book.events}
    snapshot = book.snapshot
    new_events = []
    duplicates = False
    accepted = False
    for outcome in outcomes:
        if outcome.status != "accepted" or outcome.day is None or not outcome.source_url:
            continue
        accepted = True
        rule = RULES.get(outcome.kind)
        if rule is None:
            continue
        key = outcome.kind, outcome.day
        if key in seen:
            duplicates = True
            continue
        reductions = {position.candidate.ticker: rule.reduction for position in snapshot.portfolio.positions
                      if rule.ticker is None or position.candidate.ticker == rule.ticker}
        snapshot = trim_risk_snapshot(snapshot, reductions, f"Paper risk rule · {rule.label}")
        seen.add(key)
        new_events.append(outcome)

    if snapshot is not book.snapshot:
        message = "Paper portfolio rebalanced. Proceeds moved to cash and the risk checks ran again."
    elif new_events:
        message = "No rebalance. The verified rule had no funded holdings to trim."
    elif duplicates:
        message = "No rebalance. This verified event was already applied to the current snapshot."
    elif accepted:
        message = "No rebalance. The verified event has no configured paper risk rule."
    else:
        message = "No rebalance. The review found no verified event. Holdings and cash are unchanged."

    after = ShockBook(snapshot, (*book.events, *new_events)) if new_events else book
    return PortfolioShock(book.snapshot, after, tuple(new_events), message)
