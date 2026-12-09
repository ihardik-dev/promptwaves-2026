"""Verify structured claims against facts extracted locally from practice filings."""


CLAIM_FIELDS = {
    "citation_id": {"type": "string"},
    "metric": {"type": "string", "enum": ["Revenue", "Net profit"]},
    "direction": {"type": "string", "enum": ["rose", "fell"]},
    "magnitude_pct": {"type": "number"},
    "period": {"type": "string", "enum": ["year over year"]},
}


def fact_id(fact):
    start, end = fact["span"]
    return f"{fact['source']}:{start}-{end}"


def results_summary(facts):
    directions = {fact["metric"]: fact["direction"] for fact in facts}
    return {
        ("rose", "fell"): "Revenue grew while profit fell.",
        ("fell", "rose"): "Profit rose despite lower revenue.",
        ("rose", "rose"): "Revenue and profit both grew.",
        ("fell", "fell"): "Revenue and profit both fell.",
    }[(directions["Revenue"], directions["Net profit"])]


def verify_claim(claim, expected):
    if not isinstance(claim, dict) or claim.keys() != CLAIM_FIELDS.keys():
        raise ValueError("Gemini did not return the expected claim fields.")
    if type(claim["magnitude_pct"]) not in (int, float):
        raise ValueError("Gemini did not return a numeric percentage.")
    canonical = {
        "citation_id": expected["source"],
        **{field: expected[field] for field in CLAIM_FIELDS if field != "citation_id"},
    }
    if claim != canonical:
        raise ValueError("Gemini's claim does not match the cited fact.")
    return {**canonical, "passage": expected["passage"], "quote": expected["quote"]}
