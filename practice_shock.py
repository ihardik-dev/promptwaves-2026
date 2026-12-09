"""Review scenarios against a frozen fictional research snapshot."""

import json
from pathlib import Path

from desk import CUTOFF, PRACTICE_COMPANIES, analyze


CORRECTION_PATH = Path(__file__).parent / "data" / "practice" / "correction.json"
def sample_rumour(company):
    return f"A social post claims Company {company} inflated its sales figures. No filing is attached."


def correction_document(company="A17"):
    return json.loads(CORRECTION_PATH.read_text(encoding="utf-8"))[company]


def review_feed(text, *, company="A17", use_correction=False):
    if company not in PRACTICE_COMPANIES:
        raise ValueError("Unknown practice company.")
    baseline = analyze(company)
    if use_correction:
        document = correction_document(company)
        if document["company"] != company or not any(
            source["id"] == document["supersedes"] for source in baseline["documents"]
        ):
            raise ValueError("The registered correction does not match this company's filing.")
        revised = [
            document if source["id"] == document["supersedes"] else source
            for source in baseline["documents"]
        ]
        updated = analyze(company, day=CUTOFF, documents=revised)
        review = {
            "status": "accepted",
            "text": document["text"],
            "reason": f"This registered practice release supersedes the original {company} results.",
            "source_id": document["id"],
        }
    else:
        item = text.strip()
        if not item:
            raise ValueError("Enter a feed item to review.")
        if len(item) > 2_000:
            raise ValueError("Keep the feed item within 2,000 characters.")
        updated = analyze(company, feed=item)
        review = updated["feed_review"]
    return {"baseline": baseline, "updated": updated, "review": review}
