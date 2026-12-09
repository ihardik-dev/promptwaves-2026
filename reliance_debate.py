"""Verify and weigh three signals from Reliance's dated results filing."""

import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime

from market_sources import EXCHANGE_FILING_PAGE, FILING_DATE, IST


@dataclass(frozen=True)
class FilingSignal:
    metric: str
    direction: str
    page: int
    pattern: str

    @property
    def url(self):
        return f"{EXCHANGE_FILING_PAGE.split('#', 1)[0]}#page={self.page}"


SIGNALS = {
    "revenue": FilingSignal(
        "Consolidated gross revenue", "rose", 3,
        r"Gross Revenue increased by (\d+(?:\.\d+)?)% Y-o-Y to ₹ [\d,]+ crore",
    ),
    "finance": FilingSignal(
        "Finance costs", "rose", 4,
        r"Finance Costs increased by (\d+(?:\.\d+)?)% Y-o-Y to ₹ [\d,]+ crore",
    ),
    "oil_gas": FilingSignal(
        "Oil and gas segment EBITDA", "fell", 3,
        r"Oil and Gas segment EBITDA was lower by (\d+(?:\.\d+)?)% on Y-o-Y basis",
    ),
}


def verify_signals(pdf, checked_at):
    """Export the direction of each verified signal and its check time."""
    checked_at = checked_at.astimezone(IST)
    if checked_at.date() <= FILING_DATE:
        raise ValueError("The results are not available at the requested cutoff.")

    pages = {page: " ".join(pdf.pages[page - 1].extract_text().split()) for page in (3, 4)}
    header = "Quarterly Performance (2Q FY27 vs 2Q FY26)"
    _, separator, performance = pages[3].partition(header)
    if not separator or "Media Release" not in pages[4]:
        raise ValueError("The registered quarterly performance pages could not be verified.")
    pages[3] = performance

    directions = {}
    for name, signal in SIGNALS.items():
        matches = re.findall(signal.pattern, pages[signal.page])
        if len(matches) != 1 or float(matches[0]) <= 0:
            raise ValueError(f"Could not uniquely verify {signal.metric} on PDF page {signal.page}.")
        directions[name] = signal.direction
    return {
        "filing_date": FILING_DATE.isoformat(),
        "checked_at_ist": checked_at.isoformat(timespec="seconds"),
        "directions": directions,
    }


def run_reliance_debate(check, as_of):
    """Run the three cases, their challenges, and the judge on the verified filing."""
    checked_at = datetime.fromisoformat(check["checked_at_ist"])
    expected = {name: signal.direction for name, signal in SIGNALS.items()}
    if (
        checked_at.tzinfo is None
        or not FILING_DATE < checked_at.astimezone(IST).date()
        or checked_at > as_of
        or check["filing_date"] != FILING_DATE.isoformat()
        or check["directions"] != expected
    ):
        raise ValueError("The debate requires all three verified signals from the registered filing.")

    turns = (
        {
            "role": "Upside",
            "evidence": "revenue",
            "argument": "Higher sales support a growth case. The next question is how much of that growth can last.",
            "responds_to": "Downside",
            "reply_evidence": "finance",
            "reply": "Higher financing costs are a real headwind. To judge their effect, compare the cost increase with the change in operating earnings.",
        },
        {
            "role": "Downside",
            "evidence": "finance",
            "argument": "Higher financing costs can absorb some of the benefit of higher sales. Look at what reaches profit after financing.",
            "responds_to": "Upside",
            "reply_evidence": "revenue",
            "reply": "The sales increase supports the growth case. It leaves open how much of the extra revenue converts into profit.",
        },
        {
            "role": "Risk",
            "evidence": "oil_gas",
            "argument": "Lower EBITDA in oil and gas shows why the group sales figure alone gives an incomplete picture.",
            "responds_to": "Upside",
            "reply_evidence": "revenue",
            "reply": "Group sales growth and weaker oil and gas earnings can coexist. Check which businesses are driving the gains and how repeatable they are.",
        },
    )
    return {
        "checked_at": checked_at.astimezone(IST),
        "turns": turns,
        "thesis": "The quarter supports a sales-growth case. Higher finance costs and weaker oil and gas EBITDA temper that view.",
        "strongest_objection": "The risk analyst’s objection carries the most weight. Group revenue summarizes sales across businesses, so it can obscure weaker earnings in an individual segment.",
        "revision_trigger": "Watch whether oil and gas EBITDA recovers in the next results, and whether operating earnings grow enough to cover the increase in financing costs.",
    }


def main():
    from market_cli import fetch_filing, read_results_filing

    try:
        pdf = read_results_filing(fetch_filing(10))
        check = verify_signals(pdf, datetime.now(IST))
    except (OSError, ValueError, IndexError) as exc:
        print(f"Reliance filing verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(check, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
