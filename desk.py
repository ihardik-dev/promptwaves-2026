"""Offline research slice for the fictional Section 2.4 practice market."""

import argparse
import json
import re
from pathlib import Path


DOCUMENTS = Path(__file__).parent / "data" / "practice" / "documents.json"
CUTOFF = 20
PRACTICE_COMPANIES = {
    "A17": "Consumer goods",
    "B04": "Industrials",
    "C12": "Technology",
    "D28": "Energy",
    "E43": "Healthcare",
}
RESULT = re.compile(r"(Revenue|Net profit) (rose|fell) (\d+(?:\.\d+)?)% year over year\.")


def analyze(company, day=CUTOFF, feed=None, *, documents=None):
    if not 1 <= day <= CUTOFF:
        raise ValueError("Day must be within the visible practice period (1–20).")
    if documents is None:
        documents = json.loads(DOCUMENTS.read_text(encoding="utf-8"))
    if company not in {doc["company"] for doc in documents}:
        raise ValueError("Unknown practice company.")
    visible = [doc for doc in documents if doc["company"] == company and doc["day"] <= day]
    facts = []
    for doc in visible:
        if doc["kind"] != "results":
            continue
        for match in RESULT.finditer(doc["text"]):
            metric, direction, magnitude = match.groups()
            facts.append({
                "metric": metric, "direction": direction, "magnitude_pct": float(magnitude),
                "period": "year over year", "quote": match.group(),
                "source": doc["id"], "passage": doc["passage"], "span": list(match.span()),
            })
    upside = [f["quote"] for f in facts if f["direction"] == "rose"]
    downside = [f["quote"] for f in facts if f["direction"] == "fell"]
    return {
        "dataset": "Fictional practice data", "mode": "deterministic baseline",
        "company": company, "day": day, "documents": visible, "facts": facts,
        "upside_evidence": upside, "downside_evidence": downside,
        "thesis": " ".join(upside + downside) or "No verified results available at this cutoff.",
        "forecast": {"event": "beat the practice index over four weeks", "probability": 0.5,
                     "method": "neutral baseline; insufficient validation history"},
        "feed_review": {"text": feed, "status": "unverified",
                        "reason": "User-supplied text has no authenticated source."} if feed else None,
        "disclosure": "Educational paper research. Fictional practice data.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("company", choices=PRACTICE_COMPANIES)
    parser.add_argument("--day", default=CUTOFF, type=int)
    parser.add_argument("--feed", help="Review an unverified feed item alongside the baseline.")
    args = parser.parse_args()
    try:
        print(json.dumps(analyze(args.company, args.day, args.feed), indent=2))
    except ValueError as exc:
        parser.error(str(exc))
